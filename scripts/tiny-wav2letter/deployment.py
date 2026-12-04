"""Paths and flash layout shared by the Wav2Letter deployments."""
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DEPLOYMENT = os.environ.get("ASR_DEPLOYMENT", "tiny-wav2letter")
if DEPLOYMENT not in ("tiny-wav2letter", "wav2letter-pruned"):
    raise ValueError(f"Unknown ASR deployment {DEPLOYMENT}")
FULL_MODEL = DEPLOYMENT == "wav2letter-pruned"
PROJECT = ROOT / "scripts" / DEPLOYMENT
OUT = ROOT / "artifacts" / DEPLOYMENT
SOURCE = OUT / "source"
MODEL = "wav2letter_pruned_int8" if FULL_MODEL else "tiny_wav2letter_pruned_int8"
VELA = OUT / "vela" / f"{MODEL}_vela.tflite"
BOOT_OFFSET = 0x200000 if FULL_MODEL else 0x3BB000
ARENA_BYTES = (800 if FULL_MODEL else 512) * 1024
FLASH_BYTES = 0x1000000
