#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
sdk="$root/Seeed_Grove_Vision_AI_Module_V2"
source_app="$sdk/EPII_CM55M_APP_S"
output="$root/artifacts/hand-pose/firmware"
app=tflm_yolov8_pose
variant=${1:-fixed}
elf=obj_epii_evb_icv30_bdv10/gnu_epii_evb_WLCSP65/EPII_CM55M_gnu_epii_evb_WLCSP65_s.elf

unset LD_LIBRARY_PATH PYTHONHOME
export PATH="${HIMAX_GCC:-$HOME/arm-gnu-toolchain-13.3.rel1-x86_64-arm-none-eabi/bin}:$PATH"
case "$variant" in
    official)
        build_source="$source_app"
        ;;
    fixed)
        build_source="$output/fixed/sdk-source"
        scenario="$build_source/app/scenario_app/$app"
        mkdir -p "$scenario"
        for entry in "$source_app"/*; do
            [[ ${entry##*/} == app ]] || ln -sfn "$entry" "$build_source/"
        done
        for entry in "$source_app/app"/*; do
            [[ ${entry##*/} == scenario_app ]] || ln -sfn "$entry" "$build_source/app/"
        done
        for entry in "$source_app/app/scenario_app"/*; do
            [[ ${entry##*/} == "$app" ]] || ln -sfn "$entry" "$build_source/app/scenario_app/"
        done
        cp -a "$source_app/app/scenario_app/$app/." "$scenario/"
        cp "$root/scripts/hand-pose/we2_fixed_pose.cpp" "$scenario/cvapp_yolov8_pose.cpp"
        cp "$root/artifacts/hand-pose/hand_pose_fixture.inc" "$scenario/"
        python3 - "$scenario/tflm_yolov8_pose.c" <<'PY'
from pathlib import Path
import sys

app = Path(sys.argv[1])
source = app.read_bytes().replace(b"\r\n", b"\n")
original = b"\t\tcv_yolov8_pose_init(true, true, YOLOV8_POSE_FLASH_ADDR);\n#endif\n\t    app_start_state(APP_STATE_YOLOV8_POSE);"
fixed = b"""        if (cv_yolov8_pose_init(true, true, YOLOV8_POSE_FLASH_ADDR) == 0) {
            cv_yolov8_pose_run(NULL);
        }
#endif"""
if source.count(original) != 1:
    raise SystemExit("The WE2 Pose initialization block has changed")
app.write_bytes(source.replace(original, fixed))
linker = app.with_name("TFLM_yolov8_pose_S_only.ld")
source = linker.read_text()
anchor = "* (.rodata.g_person_detect_model_data)"
if source.count(anchor) != 1:
    raise SystemExit("The WE2 Pose linker model section has changed")
linker.write_text(source.replace(anchor, anchor + "\n        *(.hand_pose_fixture)"))
PY
        ;;
    *)
        echo "Usage: $0 [official|fixed]" >&2
        exit 2
        ;;
esac

out="$output/$variant"
mkdir -p "$out/prebuilt"
cp -a "$source_app/prebuilt_libs/gnu/." "$out/prebuilt/"
if ! make -C "$build_source" -j8 APP_TYPE="$app" \
    OUT_DIR_ROOT="$out" PREBUILT_LIB="$out/prebuilt/" > "$out/build.log" 2>&1; then
    tail -n 45 "$out/build.log"
    exit 1
fi

staging=$(mktemp -d)
trap 'rm -rf -- "$staging"' EXIT
cp -a "$sdk/we2_image_gen_local/." "$staging/"
install -m 0644 "$out/$elf" "$staging/input_case1_secboot/${elf##*/}"
if ! (cd "$staging" && ./we2_local_image_gen project_case1_blp_wlcsp.json) \
    > "$out/package.log" 2>&1; then
    tail -n 45 "$out/package.log"
    exit 1
fi
install -m 0644 "$staging/output_case1_sec_wlcsp/output.img" "$out/output.img"
(cd "$out" && sha256sum "$elf" output.img > SHA256SUMS)
arm-none-eabi-nm -n "$out/$elf" | awk '/ __mm_start_addr__$/ { print }'
ls -l "$out/output.img"
