# SPDX-FileCopyrightText: Copyright 2026 Arm Limited and/or its affiliates <open-source-office@arm.com>
# SPDX-License-Identifier: Apache-2.0
"""Read WE2 experiment telemetry and optionally serve a localhost canvas viewer."""
import argparse
import base64
from collections import deque
import csv
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import struct
import zlib
import time


PERF_CSV_FIELDS = [
    'samples', 'wait_mean_us', 'pre_mean_us', 'invoke_mean_us', 'invoke_min_us',
    'invoke_max_us', 'cpu_pre_mean_us', 'npu_mean_us', 'cpu_post_mean_us',
    'post_mean_us', 'pipeline_millifps',
]
PMU_CSV_FIELDS = ['group', 'axi_mode', 'samples', 'ccntr_mean', 'c0_mean', 'c1_mean', 'c2_mean', 'c3_mean']
MEMBW_CSV_FIELDS = ['name', 'bytes', 'us', 'mbps_x100', 'ops', 'cyc_per_op_x100', 'ns_per_op_x10']
STDOUT_PREFIXES = (
    'WE2_CLOCK ', 'WE2_SRAM_LOAD ', 'WE2_COLD ', 'WE2_SINGLE ', 'WE2_PERF ',
    'WE2_PMU ', 'WE2_MEMBW_CLOCK ', 'WE2_MEMBW ', 'WE2_MEMBW_COMPLETE',
    'HAND_POSE_READY ', 'HAND_POSE_BOX ', 'HAND_POSE_COMPLETE ',
    'QRCODE_READY ', 'QRCODE_TOP ', 'QRCODE_COMPLETE ',
    'WE2_ERROR',
)


def fields(line):
    return {key: int(value) if value.lstrip('-').isdigit() else value
            for token in line.split() if '=' in token
            for key, value in [token.split('=', 1)]}


def jpeg_image(encoded):
    raw = base64.b64decode(encoded, validate=True)
    start = raw.find(b'\xff\xd8')
    end = raw.find(b'\xff\xd9', start + 2) if start >= 0 else -1
    if start < 0 or end < 0:
        raise ValueError(f'JPEG markers missing, bytes={len(raw)}, head={raw[:12].hex()}, tail={raw[-12:].hex()}')
    # Hardware DMA may include a prefix or aligned tail bytes.
    return 'data:image/jpeg;base64,' + base64.b64encode(raw[start:end + 2]).decode()


def pixel_image(line):
    values = fields(line)
    width, height, channels = values['width'], values['height'], values['channels']
    if not isinstance(width, int) or not isinstance(height, int) or not (1 <= width <= 320 and 1 <= height <= 320 and channels in (1, 3)):
        raise ValueError('Invalid pixel dimensions')
    raw = base64.b64decode(values['data'], validate=True)
    return encode_pixels(raw, width, height, channels)


def encode_pixels(raw, width, height, channels):
    if len(raw) != width * height * channels:
        raise ValueError('Pixel payload size mismatch')
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    stride = width * channels
    filtered = b''.join(b'\0' + raw[offset:offset + stride] for offset in range(0, len(raw), stride))
    png = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 0 if channels == 1 else 2, 0, 0, 0))
    png += chunk(b'IDAT', zlib.compress(filtered, 1)) + chunk(b'IEND', b'')
    return 'data:image/png;base64,' + base64.b64encode(png).decode()


class SerialLines:
    """Frame lines across bulk reads and serial timeouts."""
    def __init__(self):
        self.pending = bytearray()

    def feed(self, raw):
        self.pending.extend(raw)
        lines = self.pending.split(b'\n')
        self.pending = bytearray(lines.pop())
        if len(self.pending) > 300000:
            self.pending.clear()
            raise ValueError('Serial line exceeds 300000 bytes')
        return [line.decode('ascii', errors='replace').strip() for line in lines]


def checksum_pixels(raw):
    value = 2166136261
    for byte in raw:
        value = ((value ^ byte) * 16777619) & 0xffffffff
    return value


class Telemetry:
    def __init__(self):
        self.state = {
            'status': 'Connected. Press Reset on the board.',
            'mode': None,
            'frames_received': 0,
            'frames_rejected': 0,
            'pmu': {},
            'membw': [],
        }
        self.frame = None
        self.arrivals = deque(maxlen=30)
        self.image_transfer = None

    def reset_partial_frame(self):
        self.frame = None
        self.image_transfer = None

    def accept(self, line):
        if line.startswith(('WE2_CLOCK ', 'WE2_MEMBW_CLOCK ')):
            self.state.update(fields(line))
            self.reset_partial_frame()
            self.arrivals.clear()
            self.state.pop('frame', None)
            if line.startswith('WE2_MEMBW_CLOCK '):
                self.state['membw'] = []
                self.state['status'] = line
        elif line.startswith('WE2_SRAM_LOAD '):
            self.state['sram_load'] = fields(line)
            self.state['status'] = line
        elif line.startswith('WE2_FRAME '):
            self.frame = {**fields(line), 'points': [], 'box': None, 'image': None}
            self.image_transfer = None
        elif line.startswith(('WE2_PERF ', 'WE2_SINGLE ', 'WE2_COLD ')):
            values = fields(line)
            self.state['timing'] = values
            self.state['status'] = line
            if line.startswith('WE2_PERF '):
                return ('perf', values)
        elif line.startswith('WE2_PMU '):
            values = fields(line)
            self.state['pmu'][f"{values.get('axi_mode', 0)}:{values.get('group', '')}"] = values
            return ('pmu', values)
        elif line.startswith('WE2_MEMBW '):
            values = fields(line)
            self.state['membw'].append(values)
            self.state['status'] = line
            return ('membw', values)
        elif line.startswith('WE2_MEMBW_COMPLETE'):
            self.state['status'] = line
        elif line.startswith('WE2_ERROR') or '_ERROR ' in line or 'Init fail' in line:
            self.state['status'] = line
            self.reset_partial_frame()
        elif self.frame is not None:
            if line.startswith('HAND_POSE_BOX '):
                self.frame['box'] = fields(line)
            elif line.startswith('HAND_POSE_POINT '):
                self.frame['points'].append({'index': int(line.split()[1]), **fields(line)})
            elif line.startswith('QRCODE_TOP '):
                self.frame['box'] = fields(line)
            elif line.startswith('WE2_IMAGE_BEGIN '):
                transfer = fields(line)
                width, height, channels = transfer['width'], transfer['height'], transfer['channels']
                if not (isinstance(width, int) and isinstance(height, int) and 1 <= width <= 320 and 1 <= height <= 320 and channels in (1, 3) and transfer['bytes'] == width * height * channels):
                    raise ValueError('Invalid image header')
                self.image_transfer = {**transfer, 'pixels': bytearray()}
            elif line.startswith('WE2_IMAGE_DATA '):
                if self.image_transfer is None:
                    raise ValueError('Image data without header')
                values = fields(line)
                data = base64.b64decode(values['data'], validate=True)
                pixels = self.image_transfer['pixels']
                if values['offset'] != len(pixels) or len(data) > 384 or len(pixels) + len(data) > self.image_transfer['bytes']:
                    raise ValueError(f"Missing or invalid image chunk at {values['offset']}, expected {len(pixels)}")
                pixels.extend(data)
            elif line == 'WE2_IMAGE_END':
                transfer = self.image_transfer
                if transfer is None or len(transfer['pixels']) != transfer['bytes']:
                    raise ValueError('Incomplete image transfer')
                if checksum_pixels(transfer['pixels']) != transfer['checksum']:
                    raise ValueError('Image checksum mismatch')
                self.frame['image'] = encode_pixels(bytes(transfer['pixels']), transfer['width'], transfer['height'], transfer['channels'])
                self.image_transfer = None
            elif line.startswith('WE2_JPEG '):
                self.frame['image'] = jpeg_image(line.split(' ', 1)[1])
            elif line.startswith('WE2_PIXELS '):
                self.frame['image'] = pixel_image(line)
            elif line.startswith('WE2_END '):
                if not self.frame.get('image'):
                    raise ValueError('Frame ended without an image')
                self.frame.update(fields(line))
                now = time.monotonic()
                self.arrivals.append(now)
                fps = ((len(self.arrivals) - 1) / (now - self.arrivals[0])) if len(self.arrivals) > 1 else 0
                self.frame['preview_fps'] = fps
                self.state['frames_received'] += 1
                self.state['frame'] = self.frame
                self.state['status'] = 'Receiving camera frames'
                self.reset_partial_frame()
        return None


def receive_loop(open_serial, save_dir, telemetry, lock, stop, serial_errors, reconnect_delay=0.3):
    save_dir.mkdir(parents=True, exist_ok=True)
    with (save_dir / 'serial.log').open('w', encoding='utf-8') as log, \
         (save_dir / 'performance.csv').open('w', newline='') as perf_file, \
         (save_dir / 'pmu.csv').open('w', newline='') as pmu_file, \
         (save_dir / 'membw.csv').open('w', newline='') as membw_file:
        perf_writer = csv.DictWriter(perf_file, fieldnames=PERF_CSV_FIELDS, extrasaction='ignore')
        perf_writer.writeheader()
        perf_file.flush()
        pmu_writer = csv.DictWriter(pmu_file, fieldnames=PMU_CSV_FIELDS, extrasaction='ignore')
        pmu_writer.writeheader()
        pmu_file.flush()
        membw_writer = csv.DictWriter(membw_file, fieldnames=MEMBW_CSV_FIELDS, extrasaction='ignore')
        membw_writer.writeheader()
        membw_file.flush()

        lines = SerialLines()
        rejected = 0

        def process_line(line):
            nonlocal rejected
            if not line:
                return
            if line.startswith(('WE2_JPEG ', 'WE2_PIXELS ', 'WE2_IMAGE_DATA ')):
                log.write(f'{line.split()[0]} encoded_bytes={len(line)}\n')
            else:
                log.write(line + '\n')
            if not line.startswith('WE2_IMAGE_DATA '):
                log.flush()
            if line.startswith(STDOUT_PREFIXES) or '_ERROR ' in line:
                print(line, flush=True)
            try:
                with lock:
                    event = telemetry.accept(line)
                if event:
                    kind, values = event
                    if kind == 'perf':
                        perf_writer.writerow(values)
                        perf_file.flush()
                    elif kind == 'pmu':
                        pmu_writer.writerow(values)
                        pmu_file.flush()
                    elif kind == 'membw':
                        membw_writer.writerow(values)
                        membw_file.flush()
            except (ValueError, TypeError, KeyError) as error:
                rejected += 1
                log.write(f'FRAME_REJECTED {error}\n')
                log.flush()
                if rejected <= 3 and line.startswith(('WE2_JPEG ', 'WE2_PIXELS ', 'WE2_IMAGE_DATA ')):
                    (save_dir / f'rejected-image-{rejected}.txt').write_text(line, encoding='ascii')
                with lock:
                    telemetry.state['frames_rejected'] += 1
                    telemetry.state['status'] = f'Frame rejected: {error}'
                    telemetry.reset_partial_frame()

        while not stop.is_set():
            device = None
            try:
                device = open_serial()
                with lock:
                    if telemetry.state.get('status', '').startswith('Serial reconnecting'):
                        telemetry.state['status'] = 'Reconnected. Press Reset on the board.'
                while not stop.is_set():
                    # Avoid device.in_waiting (Win32 ClearCommError fails on some USB-CDC resets).
                    raw = device.read(4096)
                    if not raw:
                        continue
                    for line in lines.feed(raw):
                        process_line(line)
            except (*serial_errors, ValueError) as error:
                if stop.is_set():
                    break
                lines.pending.clear()
                log.write(f'SERIAL_RECONNECT {error}\n')
                log.flush()
                with lock:
                    telemetry.reset_partial_frame()
                    telemetry.state['status'] = f'Serial reconnecting after: {error}'
                stop.wait(reconnect_delay)
            finally:
                if device is not None:
                    try:
                        device.close()
                    except Exception:
                        pass


HTML = r'''<!doctype html><meta charset="utf-8"><title>WE2 model experiments</title>
<style>body{font:16px system-ui;background:#eef1f4;color:#17212b;margin:32px;max-width:1000px}h1{font-size:26px}canvas{background:#111;border-radius:10px;max-width:100%;width:640px}pre{white-space:pre-wrap}section{background:white;padding:20px;border-radius:10px;margin:16px 0}#metrics{line-height:1.8}</style>
<h1>WE2 模型实验</h1><section><div id="status">等待串口数据</div><div id="metrics"></div></section>
<canvas id="canvas" width="640" height="640"></canvas>
<p>画面显示与模型一致的裁剪区域。绿色框为最高分候选，手部叠加 21 点骨架。</p>
<pre id="clock"></pre>
<script>
const canvas=document.querySelector('canvas'),ctx=canvas.getContext('2d');let last='';
const edges=[[0,1],[1,2],[2,3],[3,4],[0,5],[5,6],[6,7],[7,8],[0,9],[9,10],[10,11],[11,12],[0,13],[13,14],[14,15],[15,16],[0,17],[17,18],[18,19],[19,20]];
function modelDims(f){if(f.width&&f.height)return [f.width,f.height];if(f.model==='pose')return [224,224];if(f.model==='qrcode-pruned'||f.model==='qrcode-pruned-sram')return [192,160];return [256,256]}
function render(f){const image=new Image();image.onload=()=>{const [mw,mh]=modelDims(f);const cw=640,ch=Math.round(640*mh/mw);if(canvas.width!==cw||canvas.height!==ch){canvas.width=cw;canvas.height=ch}ctx.drawImage(image,0,0,image.width,image.height,0,0,cw,ch);const kx=cw/mw,ky=ch/mh;
const b=f.box;if(b){const x=b.cx_milli/1000*kx,y=b.cy_milli/1000*ky,w=b.w_milli/1000*kx,h=b.h_milli/1000*ky;ctx.save();ctx.translate(x,y);ctx.rotate((b.angle_millideg||0)/1000*Math.PI/180);ctx.strokeStyle='#3aff77';ctx.lineWidth=2;ctx.strokeRect(-w/2,-h/2,w,h);ctx.restore();ctx.fillStyle='#3aff77';ctx.font='18px system-ui';ctx.fillText(`${f.model==='pose'?'hand':'class '+b.class_id} ${(b.score_milli/1000).toFixed(3)}`,8,24)}
const points=new Map(f.points.map(p=>[p.index,p]));ctx.strokeStyle='#ffd64d';for(const [a,b] of edges){const p=points.get(a),q=points.get(b);if(p&&q&&p.score_milli>=250&&q.score_milli>=250){ctx.beginPath();ctx.moveTo(p.x_milli/1000*kx,p.y_milli/1000*ky);ctx.lineTo(q.x_milli/1000*kx,q.y_milli/1000*ky);ctx.stroke()}}for(const p of points.values()){if(p.score_milli>=250){ctx.fillStyle='#ff684a';ctx.beginPath();ctx.arc(p.x_milli/1000*kx,p.y_milli/1000*ky,3,0,Math.PI*2);ctx.fill()}}};image.onerror=()=>{document.querySelector('#status').textContent='Image decode failed'};image.src=f.image}
async function update(){try{const s=await(await fetch('/api')).json();document.querySelector('#status').textContent=s.status;const sram=s.sram_load?`   SRAM_LOAD ${s.sram_load.bytes}B/${s.sram_load.us}us`:'';document.querySelector('#clock').textContent=`CPU ${s.cpu_hz||'?'} Hz   NPU ${s.npu_hz||'?'} Hz   QSPI_CLK ${s.qspi_hz||'?'} Hz   QSPI_SCK ${s.qspi_sck_hz||'?'} Hz${sram}`;
const perf=s.timing,f=s.frame;canvas.hidden=s.mode!==2;if(s.mode===2&&f){document.querySelector('#metrics').textContent=`预览接收帧率 ${f.preview_fps.toFixed(2)} FPS · Invoke ${(f.invoke_us/1000).toFixed(3)} ms (CPU ${(((f.cpu_pre_us||0)+(f.cpu_post_us||0))/1000).toFixed(3)} / NPU ${((f.npu_us||0)/1000).toFixed(3)} ms) · 成功 ${s.frames_received||0} / 拒收 ${s.frames_rejected||0}`;const key=f.sequence+':'+f.image?.length;if(key!==last&&f.image){last=key;render(f)}}else if(perf&&perf.samples){const cpuMs=(((perf.cpu_pre_mean_us||0)+(perf.cpu_post_mean_us||0))/1000).toFixed(3),npuMs=((perf.npu_mean_us||0)/1000).toFixed(3),waitMs=((perf.wait_mean_us||0)/1000).toFixed(3);document.querySelector('#metrics').textContent=`Wait ${waitMs} ms · Pre ${(perf.pre_mean_us/1000).toFixed(3)} ms · Invoke ${(perf.invoke_mean_us/1000).toFixed(3)} ms (CPU ${cpuMs} / NPU ${npuMs}) · 端到端 ${(perf.pipeline_millifps/1000).toFixed(2)} FPS · ${perf.samples} 帧`}}catch(e){document.querySelector('#status').textContent=String(e)}setTimeout(update,150)}update();
</script>'''


def main():
    import serial
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', default='COM9')
    parser.add_argument('--baud', type=int, default=921600)
    parser.add_argument('--http-port', type=int, default=8765)
    parser.add_argument('--headless', action='store_true', help='Capture serial logs and CSVs without starting the HTTP server')
    parser.add_argument('--save-dir', type=Path, default=Path('measurements') / datetime.now().strftime('%Y%m%d-%H%M%S'))
    args = parser.parse_args()
    telemetry, lock, stop = Telemetry(), threading.Lock(), threading.Event()

    def open_serial():
        return serial.Serial(
            args.port,
            args.baud,
            timeout=0.1,
            inter_byte_timeout=0.01,
            rtscts=False,
            dsrdtr=False,
        )

    if args.headless:
        print(f'Capturing {args.port} @ {args.baud} (headless). Press Reset on board, Ctrl+C to stop. Saving to {args.save_dir}', flush=True)
        try:
            receive_loop(open_serial, args.save_dir, telemetry, lock, stop, (serial.SerialException, OSError))
        except KeyboardInterrupt:
            stop.set()
        return

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/api':
                with lock:
                    body = json.dumps(telemetry.state).encode()
                content_type = 'application/json'
            elif self.path == '/':
                body, content_type = HTML.encode(), 'text/html; charset=utf-8'
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', args.http_port), Handler)
    worker = threading.Thread(
        target=receive_loop,
        args=(open_serial, args.save_dir, telemetry, lock, stop, (serial.SerialException, OSError)),
        daemon=True,
    )
    worker.start()
    print(f'Open http://127.0.0.1:{args.http_port} then press Reset. Saving to {args.save_dir}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
        worker.join(timeout=2)


if __name__ == '__main__':
    main()
