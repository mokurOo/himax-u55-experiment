#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
workspace="$root/artifacts/pose-deployment/executorch/fvp"
out=${POSE_FVP_OUT:-"$workspace"}
build="$workspace/build"
fvp_dir=${HIMAX_FVP:-"$HOME/FVP_Corstone_SSE-300"}
fvp="$fvp_dir/models/Linux64_GCC-9.3/FVP_Corstone_SSE-300_Ethos-U55"
if [[ -n ${POSE_FVP_AXF:-}${POSE_FVP_PTE:-} ]]; then
    axf=${POSE_FVP_AXF:?Set POSE_FVP_AXF and POSE_FVP_PTE to a matched pair}
    pte=${POSE_FVP_PTE:?Set POSE_FVP_AXF and POSE_FVP_PTE to a matched pair}
else
    axf="$build/bin/mlek_yolov8_pose.axf"
    pte=$(sed -n 's/^yolov8_pose_MODEL_PATH:FILEPATH=//p' "$build/CMakeCache.txt")
fi

if [[ ! -r "$axf" ]]; then
    printf 'Missing corstone-300 ExecuTorch Pose AXF at %s\n' "$axf" >&2
    exit 1
fi
[[ -r "$pte" ]] || { printf 'Missing configured PTE at %s\n' "$pte" >&2; exit 1; }

unset LD_LIBRARY_PATH PYTHONHOME
mkdir -p "$out"
rm -f "$out/uart.log" "$out/output.bin"
(
    set +eu
    source "$fvp_dir/scripts/runtime.sh"
    set -eu
    timeout "${FVP_TIMEOUT:-480s}" "$fvp" -a "$axf" \
        -C ethosu.num_macs=64 -C mps3_board.visualisation.disable-visualisation=1 \
        -C mps3_board.telnetterminal0.start_telnet=0 -C mps3_board.telnetterminal1.start_telnet=0 \
        -C mps3_board.telnetterminal2.start_telnet=0 -C mps3_board.telnetterminal5.start_telnet=0 \
        -C "mps3_board.uart0.out_file=$out/uart.log" -C mps3_board.uart0.unbuffered_output=1 \
        -C 'mps3_board.uart0.shutdown_tag=YOLOv8 pose use case terminated successfully' \
        --data "$pte@0x90000000" \
        --dump "cpu0=$out/output.bin@Memory:0x93000000,279888"
) > "$out/fvp.log" 2>&1
grep -Fq 'YOLOv8 pose use case terminated successfully' "$out/uart.log"
[[ -f "$out/output.bin" && "$(wc -c < "$out/output.bin")" -eq 279888 ]]
grep -E 'NPU TOTAL|Hand Pose Results:|use case terminated' "$out/uart.log"
if grep -Fqi '[critical]' "$out/fvp.log" ||
    ! grep -Fq 'Hand Pose Results: 1 detections' "$out/uart.log"; then
    printf 'Fixed Pose fixture failed; see %s and %s\n' "$out/uart.log" "$out/fvp.log" >&2
    exit 1
fi
