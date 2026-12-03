#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Arm Limited and/or its affiliates <open-source-office@arm.com>
# SPDX-License-Identifier: Apache-2.0
"""Verify the SHA256SUMS and ZIP integrity of a downloaded release directory."""
import argparse
import hashlib
from pathlib import Path
import zipfile


def main():
    """Verify all listed assets without extracting untrusted archive paths."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    root = args.directory.resolve()
    count = 0
    for line in (root / 'SHA256SUMS').read_text().splitlines():
        digest, name = line.split('  ', 1)
        path = (root / name).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise SystemExit('Invalid asset: ' + name)
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise SystemExit('SHA-256 mismatch: ' + name)
        if path.suffix == '.zip':
            with zipfile.ZipFile(path) as bundle:
                if bundle.testzip() is not None:
                    raise SystemExit('ZIP corruption: ' + name)
        count += 1
    print(f'Verified {count} release assets.')


if __name__ == '__main__':
    main()
