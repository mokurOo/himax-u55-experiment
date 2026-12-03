#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright 2026 Arm Limited and/or its affiliates <open-source-office@arm.com>
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
model=${1:?Usage: build.sh pose|qrcode|qrcode-pruned|qrcode-pruned-sram|membw fixed|perf|preview}
mode=${2:?Usage: build.sh pose|qrcode|qrcode-pruned|qrcode-pruned-sram|membw fixed|perf|preview}
[[ "$model" == pose || "$model" == qrcode || "$model" == qrcode-pruned || "$model" == qrcode-pruned-sram || "$model" == membw ]] || exit 2
[[ "$mode" == fixed || "$mode" == perf || "$mode" == preview ]] || exit 2
if [[ "$model" == membw && "$mode" != fixed ]]; then
    echo "membw only supports fixed mode" >&2
    exit 2
fi
sdk="$root/Seeed_Grove_Vision_AI_Module_V2"
work="$root/artifacts/board-yolo/$model"
out="$work/$mode"
build="$work/build"
mkdir -p "$out" "$build/prebuilt"
unset LD_LIBRARY_PATH PYTHONHOME
export PATH="${HIMAX_GCC:-$HOME/arm-gnu-toolchain-13.3.rel1-x86_64-arm-none-eabi/bin}:$PATH"
python3 "$root/scripts/board-yolo/prepare.py" "$root" "$work/sdk-source" "$model" "$mode"
cp -a "$sdk/EPII_CM55M_APP_S/prebuilt_libs/gnu/." "$build/prebuilt/"
if ! make -C "$work/sdk-source" -j"${HIMAX_BUILD_JOBS:-4}" APP_TYPE=tflm_yolov8_pose OUT_DIR_ROOT="$build" PREBUILT_LIB="$build/prebuilt/" > "$out/build.log" 2>&1; then
    tail -22 "$out/build.log" | cut -c 1-400
    exit 1
fi
elf="$build/obj_epii_evb_icv30_bdv10/gnu_epii_evb_WLCSP65/EPII_CM55M_gnu_epii_evb_WLCSP65_s.elf"
cp "$elf" "$out/firmware.elf"

python3 - "$root" "$out" "$model" "$mode" <<'BUILD_INPUTS'
from pathlib import Path
import hashlib, json, os, subprocess, sys
root, out = Path(sys.argv[1]), Path(sys.argv[2])
target, mode = sys.argv[3:5]
model_dir = Path(os.environ.get('WE2_MODEL_DIR', root / 'models/compiled'))
model = None if target == 'membw' else model_dir / (target + '.tflite')
meta = {'target': target, 'mode': mode,
        'qr_arena_kib': int(os.environ.get('WE2_QR_ARENA_KIB', '192')) if target.startswith('qrcode-pruned') else None,
        'model_sha256': hashlib.sha256(model.read_bytes()).hexdigest() if model else None,
        'firmware_elf_sha256': hashlib.sha256((out / 'firmware.elf').read_bytes()).hexdigest(),
        'source_commit': subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'], text=True).strip(),
        'source_dirty': bool(subprocess.check_output(['git', '-C', str(root), 'status', '--porcelain'], text=True).strip()),
        'source_files': {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
                         for name in subprocess.check_output(['git', '-C', str(root), 'ls-files', '-z', '--cached', '--others', '--exclude-standard'], text=True).split('\0')
                         if name and (root / name).is_file()},
        'board_validation': 'not performed for this rebuild',
        'memory_metrics': {'arena_used_bytes': 'runtime QRCODE_READY / HAND_POSE log',
                           'heap_peak': 'unmeasured', 'stack_peak': 'unmeasured',
                           'npu_scratch_peak': 'not separately instrumented; shared inside arena'}}
(out / 'build-inputs.json').write_text(json.dumps(meta, indent=2) + '\n')
BUILD_INPUTS

stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
cp -a "$sdk/we2_image_gen_local/." "$stage/"
cp "$elf" "$stage/input_case1_secboot/EPII_CM55M_gnu_epii_evb_WLCSP65_s.elf"
(cd "$stage" && ./we2_local_image_gen project_case1_blp_wlcsp.json) > "$out/package.log" 2>&1
cp "$stage/output_case1_sec_wlcsp/output.img" "$out/output.img"
(cd "$out" && sha256sum output.img firmware.elf > SHA256SUMS)
printf 'Built %s %s\n' "$model" "$mode"
