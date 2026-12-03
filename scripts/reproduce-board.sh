#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright 2026 Arm Limited and/or its affiliates <open-source-office@arm.com>
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
target=${1:-qrcode-pruned-sram}
mode=${2:-fixed}
origin=${3:-baseline}
case "$target" in pose|qrcode|qrcode-pruned|qrcode-pruned-sram|membw) ;; *) echo 'Unknown target' >&2; exit 2 ;; esac
case "$mode" in fixed|perf|preview) ;; *) echo 'Unknown mode' >&2; exit 2 ;; esac
case "$origin" in baseline|rebuild) ;; *) echo 'Use baseline or rebuild' >&2; exit 2 ;; esac
python3 "$root/tools/check_repro.py"
if [[ "$origin" == rebuild && "$target" != membw ]]; then
    if [[ "$target" == pose ]]; then
        bash "$root/scripts/hand-pose/run-fvp.sh"
    else
        bash "$root/scripts/$target/run-fvp.sh"
    fi
    export WE2_MODEL_DIR="$root/artifacts/board-inputs/models"
    export WE2_FIXTURE_DIR="$root/artifacts"
    mkdir -p "$WE2_MODEL_DIR"
    case "$target" in
        pose) source_model=${HAND_POSE_MODEL:-"$root/models/hand_pose.tflite"}; model="$root/artifacts/hand-pose/vela/$(basename -- "$source_model" .tflite)_vela.tflite" ;;
        qrcode) source_model=${QRCODE_MODEL:-"$root/models/qrcode.tflite"}; model="$root/artifacts/qrcode/vela/$(basename -- "$source_model" .tflite)_vela.tflite" ;;
        *) source_model=${QRCODE_PRUNED_MODEL:-"$root/models/qrcode_pruned.tflite"}; model="$root/artifacts/$target/vela/$(basename -- "$source_model" .tflite)_vela.tflite" ;;
    esac
    cp "$model" "$WE2_MODEL_DIR/$target.tflite"
else
    export WE2_MODEL_DIR="$root/models/compiled"
    export WE2_FIXTURE_DIR="$root/baselines/fixtures"
fi
# New QR builds use 192 KiB; historical replay must explicitly set 320.
export WE2_QR_ARENA_KIB=${WE2_QR_ARENA_KIB:-192}
bash "$root/scripts/board-yolo/build.sh" "$target" "$mode"
python3 "$root/scripts/board-yolo/package.py" --target "$target" --mode "$mode"
