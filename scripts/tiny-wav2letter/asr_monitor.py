"""Capture Grove Vision AI V2 Wav2Letter telemetry and decoded text."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys
import time

PREFIXES = {
    "WE2_CLOCK", "WE2_SINGLE", "WE2_PMU", "WE2_PERF", "WE2_ERROR",
    "ASR_FIXED", "ASR_LIVE", "ASR_TEXT", "ASR_READY", "ASR_GAP",
}
FIELDS = re.compile(r'(\w+)=(?:"([^"]*)"|(\S+))')


def parse(line):
    prefix, _, rest = line.partition(" ")
    if prefix not in PREFIXES:
        return None
    record = {}
    for key, quoted, bare in FIELDS.findall(rest):
        record[key] = int(bare) if re.fullmatch(r"-?\d+", bare) else bare or quoted
    if prefix == "WE2_ERROR":
        record["message"] = rest
    return prefix, record


def parse_lines(raw_bytes, messages, quiet=False):
    for raw in raw_bytes.splitlines():
        line = raw.decode("ascii", errors="replace").rstrip("\r")
        event = parse(line)
        if event is None:
            continue
        prefix, record = event
        messages[prefix].append(record)
        if quiet:
            continue
        if prefix == "ASR_FIXED":
            print(f'ASR_TEXT pass={record.get("pass", "?")} text="{record.get("text", "")}"',
                  flush=True)
        elif prefix in {"ASR_LIVE", "ASR_TEXT", "ASR_READY", "WE2_CLOCK",
                          "WE2_SINGLE", "WE2_PMU", "WE2_PERF", "WE2_ERROR", "ASR_GAP"}:
            print(line, flush=True)


def capture(device, seconds, raw_log, messages, serial_errors):
    deadline = time.monotonic() + seconds
    pending = b""
    errors = []
    while time.monotonic() < deadline:
        try:
            with device() as connection:
                while time.monotonic() < deadline:
                    chunk = connection.read(4096)
                    if not chunk:
                        continue
                    raw_log.write(chunk)
                    raw_log.flush()
                    data = pending + chunk
                    if b"\n" in data:
                        head, pending = data.rsplit(b"\n", 1)
                        parse_lines(head, messages)
                    else:
                        pending = data
                    if len(pending) > 8192:
                        pending = b""
        except serial_errors as error:
            description = str(error)
            if not errors or errors[-1] != description:
                errors.append(description)
                print(f"Serial connection: {description}", file=sys.stderr, flush=True)
            pending = b""
            time.sleep(min(.25, max(0.0, deadline - time.monotonic())))
    if pending:
        parse_lines(pending, messages)
    return errors


def _mean(rows, key):
    vals = [r[key] for r in rows if isinstance(r.get(key), (int, float))]
    return (sum(vals) / len(vals)) if vals else None


def print_telemetry_summary(messages, manifest_path):
    clocks = messages.get("WE2_CLOCK", [])
    ready_rows = messages.get("ASR_READY", [])
    singles = messages.get("WE2_SINGLE", [])
    pmu_rows = messages.get("WE2_PMU", [])

    if not (clocks or ready_rows or singles or pmu_rows):
        return

    print("\n=== WE2 Real-Board Telemetry Summary ===", flush=True)
    if clocks:
        c = clocks[-1]
        print(f"Clock: cpu={c.get('cpu_hz', 0)/1e6:.1f} MHz, npu={c.get('npu_hz', 0)/1e6:.1f} MHz, "
              f"qspi_sck={c.get('qspi_sck_hz', 0)/1e6:.1f} MHz", flush=True)

    arena_rows = [r for r in ready_rows if "arena_used" in r]
    if arena_rows:
        r = arena_rows[-1]
        used = r["arena_used"]
        cap = r.get("arena_bytes", 0)
        print(f"TFLM Arena (real-board): {used:,} B ({used/1024:.2f} KiB) / {cap:,} B ({cap/1024:.1f} KiB)",
              flush=True)
    elif manifest_path.is_file():
        print("TFLM Arena: not in capture (press board Reset AFTER starting asr_monitor.py to capture boot ASR_READY)",
              flush=True)

    if singles:
        n = len(singles)
        pre = _mean(singles, "pre_us") or 0.0
        inv = _mean(singles, "invoke_us") or 0.0
        cpre = _mean(singles, "cpu_pre_us") or 0.0
        npu = _mean(singles, "npu_us") or 0.0
        cpost = _mean(singles, "cpu_post_us") or 0.0
        post = _mean(singles, "post_us") or 0.0
        total = pre + inv + post
        print(f"Staged Latency mean over {n} windows: "
              f"pre={pre/1000:.2f} ms | invoke={inv/1000:.2f} ms "
              f"(cpu_pre={cpre/1000:.2f}, npu={npu/1000:.2f}, cpu_post={cpost/1000:.2f}) | "
              f"post={post/1000:.2f} ms | total={total/1000:.2f} ms", flush=True)

    if pmu_rows:
        by_group = defaultdict(list)
        for row in pmu_rows:
            g = row.get("group")
            if isinstance(g, int):
                by_group[g].append(row)
        print("Ethos-U55 PMU mean by group:", flush=True)
        for g in sorted(by_group):
            rows = by_group[g]
            cyc = _mean(rows, "cycle") or 0.0
            c0 = _mean(rows, "c0") or 0.0
            c1 = _mean(rows, "c1") or 0.0
            c2 = _mean(rows, "c2") or 0.0
            c3 = _mean(rows, "c3") or 0.0
            if g == 0:
                print(f"  G0 (NPU): cyc={cyc:,.0f} active={c0:,.0f} idle={c1:,.0f} "
                      f"mac_act={c2:,.0f} mac_dpu={c3:,.0f}", flush=True)
            elif g == 1:
                print(f"  G1 (Stall): wd={c0:,.0f} ib={c1:,.0f} acc={c2:,.0f} wd_ws={c3:,.0f}", flush=True)
            elif g == 2:
                print(f"  G2 (AXI0 SRAM): rd_beats={c0:,.0f} wr_beats={c1:,.0f} "
                      f"rd_stall={c2:,.0f} wr_stall={c3:,.0f}", flush=True)
            elif g == 3:
                mb = c0 * 8.0 / 1e6
                print(f"  G3 (AXI1 Flash): rd_beats={c0:,.0f} (~{mb:.3f} MB) rd_stall={c1:,.0f} "
                      f"lat64={c2:,.0f} lat256={c3:,.0f}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default="COM9")
    parser.add_argument("--baudrate", type=int, default=921600)
    parser.add_argument("--mode", choices=("fixed", "live"), required=True)
    parser.add_argument("--duration", type=float, default=30)
    parser.add_argument("--out", type=Path, default=Path("measurements"))
    parser.add_argument("--inspect", type=Path,
                        help="Parse an existing serial.log or measurement folder without opening serial port")
    args = parser.parse_args()
    if not 0 < args.duration < float("inf") or args.baudrate <= 0:
        parser.error("Duration and baudrate must be positive and finite")

    messages = defaultdict(list)
    errors = []
    if args.inspect is not None:
        log_path = args.inspect / "serial.log" if args.inspect.is_dir() else args.inspect
        if not log_path.is_file():
            print(f"Log file not found: {log_path}", file=sys.stderr)
            return 2
        parse_lines(log_path.read_bytes(), messages, quiet=True)
        args.out = log_path.parent
    else:
        try:
            import serial
        except ImportError:
            print("Install serial dependencies with: python -m pip install -r requirements.txt", file=sys.stderr)
            return 2

        args.out.mkdir(parents=True, exist_ok=True)
        print(f"Capturing {args.port} at {args.baudrate} baud. Press the board Reset button.", flush=True)
        try:
            with (args.out / "serial.log").open("wb") as raw:
                errors = capture(
                    lambda: serial.Serial(args.port, args.baudrate, timeout=.15, rtscts=False, dsrdtr=False),
                    args.duration, raw, messages, (serial.SerialException, OSError),
                )
        except KeyboardInterrupt:
            pass
    expected = f"ASR_{args.mode.upper()}"
    result = {
        "port": args.port,
        "baudrate": args.baudrate,
        "mode": args.mode,
        "duration_requested_seconds": args.duration,
        "mode_records": len(messages.get(expected, [])),
        "pmu_groups": sorted({row["group"] for row in messages["WE2_PMU"]
                              if isinstance(row.get("group"), int)}),
        "serial_errors": errors,
        "counts": {kind: len(rows) for kind, rows in sorted(messages.items())},
        "telemetry": dict(sorted(messages.items())),
    }
    (args.out / "summary.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print_telemetry_summary(messages, Path(__file__).resolve().parent / "manifest.json")
    print(f'Captured {result["mode_records"]} {expected} records to {args.out}', flush=True)
    if not result["mode_records"]:
        print(f"No {expected} records received. Check the port and firmware mode, then reset the board.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
