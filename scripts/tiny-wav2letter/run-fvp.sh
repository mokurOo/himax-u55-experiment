#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
deps="$root/.himax-deps"
source "$root/scripts/tiny-wav2letter/deployment.sh"
build="$out/fvp-build"
overlay="$out/fvp-use-cases"
fvp_dir=${HIMAX_FVP:-"$HOME/FVP_Corstone_SSE-300"}
fvp="$fvp_dir/models/Linux64_GCC-9.3/FVP_Corstone_SSE-300_Ethos-U55"
model="$out/vela/${model_name}_vela.tflite"

unset LD_LIBRARY_PATH PYTHONHOME
export PATH="$deps/venv-mlek/bin:${HIMAX_GCC:-$HOME/arm-gnu-toolchain-13.3.rel1-x86_64-arm-none-eabi/bin}:$PATH"
if [[ ${1:-} == --build ]]; then
    mkdir -p "$overlay" "$build"
    cp -a "$mlek/source/use_case/inference_runner" "$overlay/"
    python - "$overlay/inference_runner/src/UseCaseHandler.cc" <<'PY'
from pathlib import Path
import sys

handler = Path(sys.argv[1])
source = handler.read_text()
for first, following in (
    ("    /* Strings for presentation/logging. */", "    if (!RunInference"),
    ("    /* Erase. */", '    info("Final results:'),
):
    start = source.index(first)
    source = source[:start] + source[source.index(following, start):]
source = "\n".join(line for line in source.split("\n") if not any(part in line for part in (
    "auto& platform = ctx.Get", "constexpr uint32_t dataPsnTxtInfStart",
)))
handler.write_text(source)
PY
    [[ -e "$build/pyenv" ]] || ln -s "$deps/venv-mlek" "$build/pyenv"
    cmake -S "$mlek" -B "$build" -DUSE_CASE_BUILD=inference_runner \
        -Dinference_runner_DYNAMIC_MEM_LOAD_ENABLED=ON -Dinference_runner_ACTIVATION_BUF_SZ=0x00100000 \
        "-DUSE_CASES_SEARCH_DIR_LIST=$overlay" \
        -DDYNAMIC_MODEL_BASE=0x90000000 -DDYNAMIC_MODEL_SIZE=0x02000000 \
        -DDYNAMIC_IFM_BASE=0x92000000 -DDYNAMIC_IFM_SIZE=0x00008000 \
        -DDYNAMIC_OFM_BASE=0x93000000 -DDYNAMIC_OFM_SIZE=0x00008000 \
        -DETHOS_U_NPU_ENABLED=ON -DETHOS_U_NPU_CONFIG_ID=H64 -DTENSORFLOW_LITE_MICRO_CLEAN_BUILD=OFF \
        > "$build/configure.log" 2>&1 || { tail -40 "$build/configure.log"; exit 1; }
    cmake --build "$build" --parallel "${ASR_JOBS:-8}" > "$build/build.log" 2>&1 ||
        { tail -45 "$build/build.log"; exit 1; }
    exit
fi

simlimit=4
wall_timeout=180s
if [[ "$deployment" == wav2letter-pruned ]]; then
    simlimit=20
    wall_timeout=1200s
fi

input=$(realpath "${1:?Usage: run-fvp.sh --build or run-fvp.sh INPUT.bin RESULT_DIR}")
result=$(realpath -m "${2:?Provide FVP result directory}")
[[ "$result" == "$out/fvp/"* ]] || { echo "FVP results must be under $out/fvp/"; exit 2; }
[[ $(stat -c%s "$input") == 11544 ]]
mkdir -p "$result"
rm -f "$result/output.bin" "$result/uart.log"
if ! (
    set +eu
    source "$fvp_dir/scripts/runtime.sh"
    set -eu
    ulimit -c 0
    timeout -k 10s "$wall_timeout" "$fvp" -a "$build/bin/ethos-u-inference_runner.axf" \
        -C ethosu.num_macs=64 -C ethosu.diagnostics=2 -C mps3_board.visualisation.disable-visualisation=1 \
        -C mps3_board.telnetterminal0.start_telnet=0 -C mps3_board.telnetterminal1.start_telnet=0 \
        -C mps3_board.telnetterminal2.start_telnet=0 -C mps3_board.telnetterminal5.start_telnet=0 \
        -C "mps3_board.uart0.out_file=$result/uart.log" -C mps3_board.uart0.unbuffered_output=1 \
        -C 'mps3_board.uart0.shutdown_tag=Inference completed.' --simlimit "$simlimit" \
        --data "$model@0x90000000" --data "$input@0x92000000" \
        --dump "cpu0=$result/output.bin@Memory:0x93000000,4292"
) > "$result/fvp.log" 2>&1; then
    tail -35 "$result/fvp.log" "$result/uart.log" >&2
    exit 1
fi
grep -q -F 'Inference completed.' "$result/uart.log"
awk '/NPU ACTIVE cycles:/ && $NF > 0 { found=1 } END { exit !found }' "$result/uart.log"
[[ $(stat -c%s "$result/output.bin") == 4292 ]]
