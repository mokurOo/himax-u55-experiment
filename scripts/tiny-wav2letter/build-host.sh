#!/usr/bin/env bash
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
root=$(cd "$here/../.." && pwd)
sdk="$root/Seeed_Grove_Vision_AI_Module_V2/EPII_CM55M_APP_S"
dsp="$sdk/library/cmsis_dsp"
source "$root/scripts/tiny-wav2letter/deployment.sh"
source_assets="$out/source"
out="$out/host"
mkdir -p "$out"
python3 - "$source_assets/labels_wav2letter.txt" "$out/labels.inc" <<'PY'
import json
from pathlib import Path
import sys
Path(sys.argv[2]).write_text(json.dumps("".join(Path(sys.argv[1]).read_text().splitlines())) + "\n")
PY
includes=(-I"$dsp/Include" -I"$dsp/PrivateInclude" -I"$sdk/CMSIS")
sources=(TransformFunctions/{arm_rfft_fast_f32,arm_rfft_fast_init_f32,arm_cfft_f32,arm_cfft_init_f32,arm_cfft_radix8_f32,arm_bitreversal2}
         CommonTables/{arm_common_tables,arm_const_structs}
         BasicMathFunctions/arm_dot_prod_f32)
objects=()
for source in "${sources[@]}"; do
    obj="$out/${source##*/}.o"
    cc -O2 -ffunction-sections -fdata-sections "${includes[@]}" -c "$dsp/Source/$source.c" -o "$obj"
    objects+=("$obj")
done
c++ -std=c++17 -O2 -Wall -Wextra -Werror -ffp-contract=off -Wl,--gc-sections "${includes[@]}" \
    -I"$out" -I"$here/firmware" "$here/host.cpp" "$here/firmware/frontend.cpp" "${objects[@]}" -o "$out/asr-host"

[[ "$deployment" == tiny-wav2letter ]] || exit 0
alif_lib="$alif/source/lib"
alif_src="$alif_lib/mlek"
c++ -std=c++17 -O2 -ffp-contract=off -DMLEK_LOG_ENABLE -DMLEK_LOG_LEVEL=MLEK_LOG_LEVEL_ERROR -I"$alif_lib" \
    "$here/alif_reference.cpp" "$alif_src/use_case/asr/Wav2LetterPreprocess.cc" \
    "$alif_src/use_case/asr/Wav2LetterMfcc.cc" "$alif_src/common/Mfcc.cc" \
    "$alif_src/math/PlatformMath.cc" -o "$out/alif-reference"
