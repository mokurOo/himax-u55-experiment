#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Arm Limited and/or its affiliates <open-source-office@arm.com>
# SPDX-License-Identifier: Apache-2.0
"""Build source, Git bundle and exact historical WE2 deployment release assets."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]
TARGETS = ('pose', 'qrcode', 'qrcode-pruned', 'qrcode-pruned-sram', 'membw')


def sha256(path: Path) -> str:
    """Hash an artifact.

    :param path:    Input artifact.
    :returns:      SHA-256 digest.
    """
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    """Package tracked source and validated historical binaries without publishing."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tag', default='v2026.12.03-we2-board')
    parser.add_argument('--prebuilt-root', type=Path, required=True)
    args = parser.parse_args()
    dirty = subprocess.check_output(['git', '-C', str(ROOT), 'status', '--porcelain'], text=True)
    if dirty:
        raise SystemExit('Commit source changes before preparing release assets.')
    commit = subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()
    # Tag text is a path component, never a shell fragment.
    if not args.tag or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-' for c in args.tag):
        parser.error('Invalid release tag')
    output = ROOT / 'dist' / args.tag
    if output.exists():
        raise SystemExit('Output already exists; choose a new tag or inspect it before removing.')
    output.mkdir(parents=True)
    subprocess.run(['git', '-C', str(ROOT), 'archive', '--format=tar.gz', '--prefix=himax-u55-experiment/',
                    '-o', str(output / 'source.tar.gz'), commit], check=True)
    subprocess.run(['git', '-C', str(ROOT), 'bundle', 'create', str(output / 'repository.bundle'), '--all'], check=True)
    info = {'source_commit': commit, 'proposed_tag': args.tag,
            'baseline_date': '2026-12-02', 'published': False,
            'qr_arena_kib_in_historical_firmware': 320,
            'qr_arena_kib_default_for_new_builds': 192,
            'new_board_validation': False, 'bundles': {}}
    layouts = output / 'firmware-debug.zip'
    tool = Path(os.environ.get('HIMAX_GCC', str(Path.home() / 'arm-gnu-toolchain-13.3.rel1-x86_64-arm-none-eabi/bin'))) / 'arm-none-eabi-readelf'
    if not tool.is_file():
        raise SystemExit('Set up GNU 13.3.1 readelf at the documented location for release layout extraction.')
    with zipfile.ZipFile(layouts, 'w', zipfile.ZIP_DEFLATED) as debug:
        for target in TARGETS:
            source = args.prebuilt_root / target / ('grove-v2-' + target + '.zip')
            with zipfile.ZipFile(source) as bundle:
                if bundle.testzip() is not None:
                    raise ValueError('Corrupt input ZIP: ' + str(source))
                old = json.loads(bundle.read('manifest.json'))
                if old['model'] != target:
                    raise ValueError('Wrong target package: ' + target)
                for name, digest in old['files'].items():
                    if hashlib.sha256(bundle.read(name)).hexdigest() != digest:
                        raise ValueError('Package manifest mismatch: ' + target + '/' + name)
                info['bundles'][target] = {'archive': source.name, 'sha256': sha256(source),
                                          'model_bytes': old.get('model_bytes'),
                                          'firmware_source': 'existing December 2 measured workspace artifacts'}
            shutil.copy2(source, output / source.name)
            for mode in (['fixed'] if target == 'membw' else ['fixed', 'perf', 'preview']):
                elf = args.prebuilt_root / target / mode / 'firmware.elf'
                image = args.prebuilt_root / target / mode / 'output.img'
                with zipfile.ZipFile(source) as bundle:
                    if hashlib.sha256(bundle.read(mode + '/output.img')).hexdigest() != sha256(image):
                        raise ValueError('Image differs from packaged firmware: ' + target + '/' + mode)
                layout = subprocess.check_output([str(tool), '-SW', '-lW', str(elf)], text=True)
                debug.write(elf, target + '/' + mode + '/firmware.elf')
                debug.writestr(target + '/' + mode + '/layout.txt', layout)
    (output / 'release-manifest.json').write_text(json.dumps(info, indent=2) + '\n')
    shutil.copy2(ROOT / 'RELEASE_NOTES.md', output / 'RELEASE_NOTES.md')
    assets = sorted(p for p in output.iterdir() if p.is_file())
    (output / 'SHA256SUMS').write_text(''.join(sha256(p) + '  ' + p.name + '\n' for p in assets))
    print('Release assets:', output)
    print('Source commit:', commit)
    print('No remote commit, tag or release was created.')


if __name__ == '__main__':
    main()
