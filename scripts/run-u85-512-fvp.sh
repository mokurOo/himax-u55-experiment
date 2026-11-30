#!/usr/bin/env bash
set -eo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
out="$root/artifacts/u85-512"
fvp_dir=${HIMAX_FVP_320:-"$HOME/FVP_Corstone_SSE-320"}
firmware="$out/build/bin/mlek_inference_runner.axf"
mkdir -p "$out"
cp "$root/configs/u85-512/vela.ini" "$out/vela.ini"
cp "$root/configs/u85-512/ta_512.cmake" "$out/ta_512.cmake"

case "${1:-}" in
    hand-pose)
        model="$out/hand-pose/model_int8_pixel_split_branchwise_vela.tflite"
        input="$root/artifacts/hand-pose/input-f32.bin"
        bytes=279888 ;;
    qrcode)
        model="$out/qrcode/model_int8_vela.tflite"
        input="$root/artifacts/qrcode/input-int8.bin"
        bytes=258048 ;;
    *)
        printf 'Usage: %s hand-pose|qrcode\n' "$0" >&2
        exit 2 ;;
esac
run="$out/$1"

unset LD_LIBRARY_PATH PYTHONHOME
set +e
source "$fvp_dir/scripts/runtime.sh"
set -eu
rm -f "$run/uart.log" "$run/output.bin"
timeout "${FVP_TIMEOUT:-900s}" "$fvp_dir/models/Linux64_GCC-9.3/FVP_Corstone_SSE-320" \
    -a "$firmware" \
    -C core_clk.mul=400000000 \
    -C mps4_board.subsystem.ethosu.num_macs=512 \
    -C mps4_board.visualisation.disable-visualisation=1 \
    -C vis_hdlcd.disable_visualisation=1 \
    -C mps4_board.telnetterminal0.start_telnet=0 -C mps4_board.telnetterminal1.start_telnet=0 \
    -C mps4_board.telnetterminal2.start_telnet=0 -C mps4_board.telnetterminal5.start_telnet=0 \
    -C "mps4_board.uart0.out_file=$run/uart.log" -C mps4_board.uart0.unbuffered_output=1 \
    -C 'mps4_board.uart0.shutdown_tag=Inference completed.' \
    --data "$model@0x90000000" --data "$input@0x92000000" \
    --dump "mps4_board.subsystem.cpu0=$run/output.bin@Memory:0x93000000,$bytes" --stat \
    > "$run/fvp.log" 2>&1
grep -Fq 'Inference completed.' "$run/uart.log"
[[ -f "$run/output.bin" && "$(wc -c < "$run/output.bin")" -eq "$bytes" ]]
