#!/usr/bin/env bash
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
root=$(cd "$here/../.." && pwd)
mode=${1:?Usage: build.sh fixed or build.sh live [--hop-slots N] [--rms-threshold N]}
shift
[[ "$mode" == fixed || "$mode" == live ]]
source "$root/scripts/tiny-wav2letter/deployment.sh"
sdk="$root/Seeed_Grove_Vision_AI_Module_V2"
build="$out/$mode/build"
mkdir -p "$build/prebuilt"
exec 9>"$out/sdk-source.lock"
flock 9
unset LD_LIBRARY_PATH PYTHONHOME
export PATH="${HIMAX_GCC:-$HOME/arm-gnu-toolchain-13.3.rel1-x86_64-arm-none-eabi/bin}:$PATH"
export PYTHONDONTWRITEBYTECODE=1
"$root/.himax-deps/venv-mlek/bin/python" "$here/prepare.py" "$mode" "$@"
cp -a "$sdk/EPII_CM55M_APP_S/prebuilt_libs/gnu/." "$build/prebuilt/"
if ! make -C "$out/sdk-source" -j"${ASR_JOBS:-8}" APP_TYPE=tflm_yolov8_pose \
    OUT_DIR_ROOT="$build" PREBUILT_LIB="$build/prebuilt/" > "$out/$mode/build.log" 2>&1; then
    grep -nE 'error:|Error|undefined reference|overflowed' "$out/$mode/build.log" | tail -30 | cut -c1-360
    exit 1
fi
elf="$build/obj_epii_evb_icv30_bdv10/gnu_epii_evb_WLCSP65/EPII_CM55M_gnu_epii_evb_WLCSP65_s.elf"
cp "$elf" "$out/$mode/firmware.elf"
stage="$out/$mode/image-gen"
cp -a "$sdk/we2_image_gen_local/." "$stage/"
cp "$elf" "$stage/input_case1_secboot/EPII_CM55M_gnu_epii_evb_WLCSP65_s.elf"
(cd "$stage" && ./we2_local_image_gen project_case1_blp_wlcsp.json) > "$out/$mode/package.log" 2>&1
grep -q -F 'IMAGE GEN DONE' "$out/$mode/package.log"
cp "$stage/output_case1_sec_wlcsp/output.img" "$out/$mode/output.img"
arm-none-eabi-size -A -x "$elf" > "$out/$mode/size.txt"
arm-none-eabi-nm -S "$elf" > "$out/$mode/symbols.txt"
arm-none-eabi-objdump -h "$elf" > "$out/$mode/sections.txt"
(cd "$out/$mode" && sha256sum output.img firmware.elf > SHA256SUMS)
printf 'Built %s\n' "$mode"
