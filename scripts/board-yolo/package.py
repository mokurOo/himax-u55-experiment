#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Arm Limited and/or its affiliates <open-source-office@arm.com>
# SPDX-License-Identifier: Apache-2.0
"""Package selected, explicitly paired WE2 firmware and model inputs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[2]
TARGETS = ('pose', 'qrcode', 'qrcode-pruned', 'qrcode-pruned-sram', 'membw')


def sha256(path: Path) -> str:
    """Hash one file.

    :param path:    File to hash.
    :returns:      SHA-256 digest.
    """
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    """Validate inputs and create selected Windows deployment bundles."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', action='append', choices=TARGETS)
    parser.add_argument('--mode', action='append', choices=('fixed', 'perf', 'preview'))
    args = parser.parse_args()
    model_dir = Path(os.environ.get('WE2_MODEL_DIR', ROOT / 'models/compiled'))
    fixture_dir = Path(os.environ.get('WE2_FIXTURE_DIR', ROOT / 'baselines/fixtures'))
    sdk = ROOT / 'Seeed_Grove_Vision_AI_Module_V2'
    commit = subprocess.check_output(['git', '-C', str(sdk), 'rev-parse', 'HEAD'], text=True).strip()
    source_commit = subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()
    for target in args.target or TARGETS:
        modes = args.mode or (['fixed'] if target == 'membw' else ['fixed', 'perf', 'preview'])
        if target == 'membw' and modes != ['fixed']:
            parser.error('membw only supports --mode fixed')
        work = ROOT / 'artifacts/board-yolo' / target
        inputs = {
            'xmodem_send.py': sdk / 'xmodem/xmodem_send.py',
            'requirements.txt': ROOT / 'requirements/board-host.txt',
            'viewer.py': ROOT / 'scripts/board-yolo/viewer.py',
            'flash.ps1': ROOT / 'scripts/board-yolo/flash.ps1',
            'README.md': ROOT / 'BOARD_YOLO_REPRO.md',
            'BOARD_YOLO_RESULTS.md': ROOT / 'BOARD_YOLO_RESULTS.md',
        }
        if target != 'membw':
            inputs['model.tflite'] = model_dir / (target + '.tflite')
        for mode in modes:
            inputs[mode + '/output.img'] = work / mode / 'output.img'
            # The builder records the exact inputs used by prepare.py.
            meta = json.loads((work / mode / 'build-inputs.json').read_text())
            if target != 'membw' and meta['model_sha256'] != sha256(inputs['model.tflite']):
                raise ValueError(f'{target}/{mode}: firmware/model mismatch; rebuild with WE2_MODEL_DIR')
            inputs[mode + '/build-inputs.json'] = work / mode / 'build-inputs.json'
        for path in inputs.values():
            if not path.is_file():
                raise FileNotFoundError(path)
        if target != 'membw' and 0x3BB000 + inputs['model.tflite'].stat().st_size > 0x1000000:
            raise ValueError('Model exceeds 16 MiB flash')
        bundle = work / 'windows'
        # Delete only the generated bundle underneath this target's output folder.
        if bundle.exists():
            if bundle.is_symlink() or bundle.resolve().parent != work.resolve():
                raise ValueError('Unexpected bundle output path')
            shutil.rmtree(bundle)
        bundle.mkdir(parents=True)
        for name, source in inputs.items():
            destination = bundle / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
        manifest = {
            'model': target, 'sdk_commit': commit, 'source_commit': source_commit,
            'validation': 'Packaged build outputs; no new real-board validation is implied.',
            'model_source': str(model_dir.relative_to(ROOT)) if model_dir.is_relative_to(ROOT) else str(model_dir),
            'fixture_source': str(fixture_dir),
            'flash_offset': None if target == 'membw' else '0x3BB000',
            'files': {name: sha256(bundle / name) for name in inputs},
        }
        (bundle / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
        paths = sorted(p for p in bundle.rglob('*') if p.is_file())
        (bundle / 'SHA256SUMS').write_text(''.join(sha256(p) + '  ' + p.relative_to(bundle).as_posix() + '\n' for p in paths))
        archive = work / ('grove-v2-' + target + '.zip')
        with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as handle:
            for path in sorted(bundle.rglob('*')):
                if path.is_file():
                    handle.write(path, path.relative_to(bundle))
        with zipfile.ZipFile(archive) as handle:
            if handle.testzip() is not None:
                raise ValueError('Corrupt deployment ZIP')
        print(archive)


if __name__ == '__main__':
    main()
