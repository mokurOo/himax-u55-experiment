#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
source "$root/scripts/tiny-wav2letter/deployment.sh"
fixtures="$mlek/resources/asr"
vela="$root/.himax-deps/venv-vela/bin/vela"

mkdir -p "$out/source" "$out/vela"
for original in "$model_source/$model_name.tflite" "$model_source"/{ifm0.npy,ofm0.npy} \
                "$fixtures"/labels/labels_wav2letter.txt "$fixtures"/samples/{testing_routine.wav,i_tell_you.wav,files.md}; do
    cached="$out/source/${original##*/}"
    if [[ -e "$cached" ]]; then cmp "$original" "$cached"; else install -m 444 "$original" "$cached"; fi
done
(
    cd "$out/source"
    if [[ -e SHA256SUMS ]]; then
        sha256sum -c SHA256SUMS
    else
        sha256sum *.tflite *.npy *.wav labels_wav2letter.txt files.md > SHA256SUMS
        chmod a-w SHA256SUMS
    fi
)
[[ $("$vela" --version) == 5.2.0 ]]
report_options=()
if [[ "$deployment" == tiny-wav2letter ]]; then
    report_options=(--verbose-operators --show-cpu-operations --verbose-cycle-estimate)
fi
"$vela" --accelerator-config ethos-u55-64 --config "$root/ML_FVP_EVALUATION/vela/himax_vela.ini" \
    --system-config My_Sys_Cfg --memory-mode My_Mem_Mode_Parent --optimise Performance \
    "${report_options[@]}" --output-dir "$out/vela" \
    "$out/source/$model_name.tflite" > "$out/vela/compile.log" 2>&1 ||
    { tail -40 "$out/vela/compile.log"; exit 1; }
