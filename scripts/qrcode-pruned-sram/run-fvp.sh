#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright 2026 Arm Limited and/or its affiliates <open-source-office@arm.com>
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
deps="$root/.himax-deps"
out="$root/artifacts/qrcode-pruned-sram"
build="$out/fvp-build"
fvp_dir=${HIMAX_FVP:-"$HOME/FVP_Corstone_SSE-300"}
fvp="$fvp_dir/models/Linux64_GCC-9.3/FVP_Corstone_SSE-300_Ethos-U55"
python=${QRCODE_PYTHON:-"$root/.himax-deps/venv-reference/bin/python"}
source_model=${QRCODE_PRUNED_MODEL:-"$root/models/qrcode_pruned.tflite"}
image=${QRCODE_PRUNED_IMAGE:-"$root/samples/qrcode_pruned.bmp"}
model="$out/vela/$(basename -- "$source_model" .tflite)_vela.tflite"

unset LD_LIBRARY_PATH PYTHONHOME
export PATH="$deps/venv-mlek/bin:${HIMAX_GCC:-$HOME/arm-gnu-toolchain-13.3.rel1-x86_64-arm-none-eabi/bin}:$PATH"
mkdir -p "$out/vela" "$out/fvp" "$build"
rm -f "$out/fvp/output.bin" "$out/fvp/uart.log"
"$python" "$root/scripts/qrcode-pruned/validate.py" prepare "$source_model" "$image" "$out"
"$deps/venv-vela/bin/vela" --accelerator-config ethos-u55-64 \
    --config "$root/configs/u55/vela_sram_only.ini" --system-config My_Sys_Cfg \
    --memory-mode Sram_Only --optimise Performance --verbose-operators --show-cpu-operations \
    --verbose-cycle-estimate --output-dir "$out/vela" "$source_model" > "$out/vela/compile.log" 2>&1

overlay="$out/fvp-use-cases"
mkdir -p "$overlay"
cp -a "$deps/mlek-22.02/source/use_case/inference_runner" "$overlay/"
python3 - "$overlay/inference_runner/src/UseCaseHandler.cc" <<'PY'
from pathlib import Path
import sys

handler = Path(sys.argv[1])
source = handler.read_text()
for first, next_section in (
    ("    /* Strings for presentation/logging. */", "    if (!RunInference"),
    ("    /* Erase. */", '    info("Final results:'),
):
    start = source.index(first)
    source = source[:start] + source[source.index(next_section, start):]
source = "\n".join(line for line in source.split("\n") if not any(part in line for part in (
    "auto& platform = ctx.Get", "constexpr uint32_t dataPsnTxtInfStart",
)))
source = source.replace("    if (!RunInference", '    info("QRCODE_PRUNED_SRAM_INVOKE_BEGIN\\n");\n    if (!RunInference', 1)
handler.write_text(source)
PY

[[ -e "$build/pyenv" ]] || ln -s "$deps/venv-mlek" "$build/pyenv"
if ! cmake -S "$deps/mlek-22.02" -B "$build" -DUSE_CASE_BUILD=inference_runner \
    -Dinference_runner_DYNAMIC_MEM_LOAD_ENABLED=ON -Dinference_runner_ACTIVATION_BUF_SZ=0x00100000 \
    "-DUSE_CASES_SEARCH_DIR_LIST=$overlay" \
    -DDYNAMIC_MODEL_BASE=0x90000000 -DDYNAMIC_MODEL_SIZE=0x02000000 \
    -DDYNAMIC_IFM_BASE=0x92000000 -DDYNAMIC_IFM_SIZE=0x00008000 \
    -DDYNAMIC_OFM_BASE=0x93000000 -DDYNAMIC_OFM_SIZE=0x00008000 \
    -DETHOS_U_NPU_ENABLED=ON -DETHOS_U_NPU_CONFIG_ID=H64 -DTENSORFLOW_LITE_MICRO_CLEAN_BUILD=OFF \
    > "$build/configure.log" 2>&1; then
    tail -n 40 "$build/configure.log"
    exit 1
fi
if ! cmake --build "$build" --parallel "${HIMAX_BUILD_JOBS:-4}" > "$build/build.log" 2>&1; then
    tail -n 45 "$build/build.log"
    exit 1
fi

if ! (
    set +eu
    source "$fvp_dir/scripts/runtime.sh"
    set -eu
    timeout 480s "$fvp" -a "$build/bin/ethos-u-inference_runner.axf" \
        -C ethosu.num_macs=64 -C ethosu.diagnostics=2 -C mps3_board.visualisation.disable-visualisation=1 \
        -C mps3_board.telnetterminal0.start_telnet=0 -C mps3_board.telnetterminal1.start_telnet=0 \
        -C mps3_board.telnetterminal2.start_telnet=0 -C mps3_board.telnetterminal5.start_telnet=0 \
        -C "mps3_board.uart0.out_file=$out/fvp/uart.log" -C mps3_board.uart0.unbuffered_output=1 \
        -C 'mps3_board.uart0.shutdown_tag=Inference completed.' --simlimit 4 \
        --data "$model@0x90000000" --data "$out/input-int8.bin@0x92000000" \
        --dump "cpu0=$out/fvp/output.bin@Memory:0x93000000,26460"
) > "$out/fvp/fvp.log" 2>&1; then
    tail -n 40 "$out/fvp/fvp.log" "$out/fvp/uart.log" >&2
    exit 1
fi
grep -Fq 'Inference completed.' "$out/fvp/uart.log"
awk '/NPU ACTIVE cycles:/ && $NF > 0 { found=1 } END { exit !found }' "$out/fvp/uart.log"
"$python" "$root/scripts/qrcode-pruned/validate.py" compare "$out"
(cd "$out" && sha256sum "${model#"$out/"}" fvp-build/bin/ethos-u-inference_runner.axf > SHA256SUMS)
