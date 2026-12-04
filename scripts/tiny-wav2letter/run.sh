#!/usr/bin/env bash
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
root=$(cd "$here/../.." && pwd)
out="$root/artifacts/tiny-wav2letter"
sdk="$root/Seeed_Grove_Vision_AI_Module_V2"
python=${ASR_PYTHON:-"$HOME/documents/python/yolo_hand/.venv/bin/python"}
export PYTHONDONTWRITEBYTECODE=1 TF_CPP_MIN_LOG_LEVEL=3
mkdir -p "$out"
git -C "$sdk" status --short > "$out/sdk-status.before"
git -C "$sdk" rev-parse HEAD > "$out/sdk-head.before"
status=0
"$here/compile.sh"
"$python" "$here/validate.py" inspect
"$here/run-fvp.sh" --build
"$python" "$here/validate.py" parity
"$here/build-host.sh"
"$python" "$here/validate.py" audio --host "$out/host/asr-host" || status=1
"$python" "$here/validate.py" alif --host "$out/host/alif-reference" || status=1
"$here/build.sh" fixed
"$here/build.sh" live
"$python" "$here/package.py"
"$python" "$here/report.py" || status=1
exit "$status"
