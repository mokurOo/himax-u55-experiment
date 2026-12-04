"""Build and verify the full Wav2Letter Windows bundle."""
import os
from pathlib import Path
import runpy
import sys

if __name__ == "__main__":
    os.environ["ASR_DEPLOYMENT"] = "wav2letter-pruned"
    shared = Path(__file__).resolve().parents[1] / "tiny-wav2letter"
    sys.path.insert(0, str(shared))
    runpy.run_path(str(shared / "package.py"), run_name="__main__")
