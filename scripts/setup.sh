#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$root"
# Each dependency is pinned in dependencies.lock.json. Existing checkouts are preserved.
python3 - "$root" <<'PY'
from pathlib import Path
import json, subprocess, sys
root=Path(sys.argv[1]); lock=json.loads((root/'dependencies.lock.json').read_text())
for name in ('ML_FVP_EVALUATION','Seeed_Grove_Vision_AI_Module_V2'):
    entry=lock[name]; target=root/name
    if target.exists():
        head=subprocess.check_output(['git','-C',str(target),'rev-parse','HEAD'],text=True).strip()
        if head!=entry['commit']: raise SystemExit(f'{name}: unexpected revision {head}')
    else:
        subprocess.run(['git','clone',entry['url'],str(target)],check=True)
        subprocess.run(['git','-C',str(target),'checkout','--detach',entry['commit']],check=True)
    subprocess.run(['git','-C',str(target),'submodule','update','--init','--recursive'],check=True)
    patch=root/'patches'/f'{name}.patch'
    if patch.exists():
        applied=subprocess.run(['git','-C',str(target),'apply','--reverse','--check',str(patch)],capture_output=True)
        if applied.returncode:
            subprocess.run(['git','-C',str(target),'apply','--check',str(patch)],check=True)
            subprocess.run(['git','-C',str(target),'apply',str(patch)],check=True)
PY
mkdir -p .himax-deps
for env in mlek vela reference; do
    [[ -x ".himax-deps/venv-$env/bin/python" ]] || python3 -m venv ".himax-deps/venv-$env"
    ".himax-deps/venv-$env/bin/python" -m pip install -r "requirements/$env.txt"
done
archive="$root/.himax-deps/ml-embedded-evaluation-kit-22.02.tar.gz"
if [[ ! -f "$archive" ]]; then
    url=$(python3 -c 'import json; print(json.load(open("dependencies.lock.json"))["mlek-22.02"]["url"])')
    curl --fail --location --retry 3 "$url" -o "$archive"
fi
python3 - "$archive" <<'PY'
import hashlib,json,sys
from pathlib import Path
expected=json.load(open('dependencies.lock.json'))['mlek-22.02']['sha256']
if hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest()!=expected:
    raise SystemExit('MLEK archive SHA-256 mismatch')
PY
mlek="$root/.himax-deps/mlek-22.02"
if [[ ! -d "$mlek" ]]; then
    tar -xzf "$archive" -C "$root/.himax-deps"
    patch -d "$mlek" -p1 --batch < "$root/patches/mlek-22.02.patch"
fi
if [[ ! -f "$mlek/dependencies/.himax-deps-ready" ]]; then
    "$root/.himax-deps/venv-mlek/bin/python" - "$mlek" <<'PYDEPS'
from pathlib import Path
import runpy,sys
mlek=Path(sys.argv[1])
runpy.run_path(str(mlek/'download_dependencies.py'))['main'](mlek/'dependencies')
PYDEPS
    touch "$mlek/dependencies/.himax-deps-ready"
fi
printf 'Source and Python dependencies prepared. Set HIMAX_FVP and HIMAX_GCC as described in README.md.\n'
