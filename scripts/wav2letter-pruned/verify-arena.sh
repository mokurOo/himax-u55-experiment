#!/usr/bin/env bash
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
root=$(cd "$here/../.." && pwd)
out="$root/artifacts/wav2letter-pruned"
mlek="$root/.himax-deps/mlek-22.02"
sdk="$out/sdk-source"
tflm="$sdk/library/inference/tflmtag2412_u55tag2411"
fvp_build="$out/fvp-build"
probe="$out/fvp/we2-arena"
fvp_dir=${HIMAX_FVP:-"$HOME/FVP_Corstone_SSE-300"}
fvp="$fvp_dir/models/Linux64_GCC-9.3/FVP_Corstone_SSE-300_Ethos-U55"
gcc=${HIMAX_GCC:-"$HOME/arm-gnu-toolchain-13.3.rel1-x86_64-arm-none-eabi/bin"}
objects="$fvp_build/CMakeFiles/ethos-u-inference_runner.dir/source/hal"
archive="$out/fixed/build/obj_epii_evb_icv30_bdv10/gnu_epii_evb_WLCSP65/libtflmtag2412_u55tag2411_cmsisnn_gnu.a"
mkdir -p "$probe"
"$gcc/arm-none-eabi-g++" -std=c++17 -O2 -mthumb -mcpu=cortex-m55 -mfloat-abi=hard \
    -ffunction-sections -fdata-sections -fno-rtti -fno-exceptions \
    -DTF_LITE_STATIC_MEMORY -DETHOS_U -DETHOSU55 -DETHOSU_ARCH=u55 \
    -I"$sdk/app/scenario_app/tflm_yolov8_pose" -I"$tflm" \
    -I"$tflm/third_party/flatbuffers/include" -I"$tflm/third_party/gemmlowp" \
    -I"$tflm/third_party/ruy" -I"$mlek/dependencies/core-platform/drivers/uart/include" \
    -T "$mlek/scripts/cmake/platforms/mps3/mps3-sse-300.ld" -Wl,--gc-sections,-Map,"$probe/probe.map" \
    --specs=nosys.specs "$here/arena_probe.cpp" "$objects/profiles/bare-metal/bsp/retarget.c.obj" \
    "$objects/cmsis_device/source/handlers.c.obj" "$archive" \
    "$fvp_build/lib/libcmsis_device.a" "$fvp_build/lib/libethosu_uart_cmsdk_apb.a" \
    -o "$probe/probe.elf"
rm -f "$probe/uart.log"
(
    set +eu
    source "$fvp_dir/scripts/runtime.sh"
    set -eu
    timeout 60s "$fvp" -a "$probe/probe.elf" \
        -C ethosu.num_macs=64 -C mps3_board.visualisation.disable-visualisation=1 \
        -C mps3_board.telnetterminal0.start_telnet=0 -C mps3_board.telnetterminal1.start_telnet=0 \
        -C mps3_board.telnetterminal2.start_telnet=0 -C mps3_board.telnetterminal5.start_telnet=0 \
        -C "mps3_board.uart0.out_file=$probe/uart.log" -C mps3_board.uart0.unbuffered_output=1 \
        -C 'mps3_board.uart0.shutdown_tag=WE2_ARENA measured' --simlimit 1 \
        --data "$out/vela/wav2letter_pruned_int8_vela.tflite@0x90000000"
) > "$probe/fvp.log" 2>&1
cat "$probe/uart.log"
python3 - "$probe" "$archive" <<'PY'
import hashlib
import json
from pathlib import Path
import re
import sys

directory, archive = map(Path, sys.argv[1:])
match = re.search(r"^WE2_ARENA used=(\d+) reserved=(\d+)$", (directory / "uart.log").read_text(), re.M)
if not match:
    raise RuntimeError("WE2 TFLM arena probe did not finish")
used, reserved = map(int, match.groups())
if not 0 < used <= reserved == 800 * 1024:
    raise RuntimeError("WE2 TFLM arena allocation exceeds budget")
report = {
    "arena_used_bytes": used,
    "arena_bytes": reserved,
    "arena_headroom_bytes": reserved - used,
    "sdk_tflm_archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
    "platform": "Cortex-M55 Corstone-300 FVP",
}
(directory / "gate.json").write_text(json.dumps(report, indent=2) + "\n")
PY
