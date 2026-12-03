#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Arm Limited and/or its affiliates <open-source-office@arm.com>
# SPDX-License-Identifier: Apache-2.0
"""Check immutable source inputs and archived experimental evidence offline."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    """Check every baseline hash and known correctness result."""
    manifest = json.loads((ROOT / 'baselines/manifest.json').read_text())
    for name, expected in manifest['files'].items():
        path = ROOT / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise SystemExit('Baseline mismatch: ' + name)
    for name in ('qrcode-pruned', 'qrcode-pruned-sram'):
        result = json.loads((ROOT / 'evidence/fvp' / name / 'comparison.json').read_text())
        if not result['raw_outputs_identical'] or result['max_abs_int8_diff'] != 0:
            raise SystemExit('Archived reference mismatch: ' + name)
    sizes = {'qrcode': 1211904, 'qrcode-pruned': 361008, 'qrcode-pruned-sram': 357680}
    for name, expected in sizes.items():
        if (ROOT / 'models/compiled' / (name + '.tflite')).stat().st_size != expected:
            raise SystemExit('Compiled model size mismatch: ' + name)
    print(f"Verified {len(manifest['files'])} baseline files and archived FVP comparisons.")
    print('This checks archived evidence; it does not execute a new FVP or board inference.')


if __name__ == '__main__':
    main()
