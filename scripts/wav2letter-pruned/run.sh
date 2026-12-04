#!/usr/bin/env bash
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
root=$(cd "$here/../.." && pwd)
shared="$root/scripts/tiny-wav2letter"
out="$root/artifacts/wav2letter-pruned"
sdk="$root/Seeed_Grove_Vision_AI_Module_V2"
python=${ASR_PYTHON:-"$HOME/documents/python/yolo_hand/.venv/bin/python"}
export ASR_DEPLOYMENT=wav2letter-pruned PYTHONDONTWRITEBYTECODE=1 TF_CPP_MIN_LOG_LEVEL=3 OPENBLAS_NUM_THREADS=1
mkdir -p "$out"
git -C "$sdk" status --short > "$out/sdk-status.before"
git -C "$sdk" rev-parse HEAD > "$out/sdk-head.before"
test ! -s "$out/sdk-status.before"
rm -f "$out"/{fixed/gate.json,live/gate.json,fvp/parity.json,fvp/audio.json,fvp/we2-arena/gate.json,package-gate.json}

status=0
"$shared/compile.sh"
"$python" "$shared/validate.py" inspect || status=1
"$shared/run-fvp.sh" --build
"$shared/build-host.sh"
"$out/host/asr-host" measure | tee "$out/host/measure.json"
"$python" "$shared/validate.py" parity &
parity=$!
"$python" "$shared/validate.py" audio --host "$out/host/asr-host" &
audio=$!
for mode in fixed live; do
    if "$shared/build.sh" "$mode"; then
        PYTHONPATH="$shared" "$python" -c 'import sys; from report import elf_gate; elf_gate(sys.argv[1])' "$mode" ||
            status=1
    else
        status=1
    fi
done
"$here/verify-arena.sh" || status=1
wait "$parity" || status=1
wait "$audio" || status=1
"$python" "$here/package.py" || status=1
ASR_DEPLOYMENT=tiny-wav2letter "$python" "$shared/package.py" || status=1
"$python" "$here/verify-package.py" || status=1
"$python" "$here/report.py" | tee "$out/codex_report.md" || status=1
exit "$status"
