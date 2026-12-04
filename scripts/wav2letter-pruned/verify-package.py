"""Check the two release archives, PowerShell flashers and UART captures."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts/wav2letter-pruned"
SDK = ROOT / "Seeed_Grove_Vision_AI_Module_V2"
MEMBERS = {"model.tflite", "fixed/output.img", "live/output.img", "flash.ps1",
           "asr_monitor.py", "xmodem_send.py", "requirements.txt", "manifest.json",
           "README.md", "SHA256SUMS"}
FIXED = b'ASR_FIXED pass=0 rms=250 peak=993 windows=2 text="test fixture"\r\n'
LIVE = (b'ASR_LIVE pass=0 end_slot=12 rms=1940 peak=5200 dc=-12 clip=0 dropped=0 '
        b'silent=0 text="i tell you" window="i tell you it is"\r\n')
MOCK_SERIAL = '''
from pathlib import Path

class SerialException(Exception):
    pass

class Serial:
    def __init__(self, port, baudrate, **kwargs):
        assert (port, baudrate) == ("COM9", 921600)
        self.data = Path("mock-uart.bin").read_bytes()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def read(self, size):
        chunk, self.data = self.data[:23], self.data[23:]
        return chunk
'''


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def check_flasher(script, offset):
    source = script.read_text()
    require(re.search(r"(?m)^    & \$python @arguments\n"
                      r"    if \(\$LASTEXITCODE -ne 0\) \{ throw 'WE2 XMODEM transfer failed' \}$", source)
            and source.count("@arguments") == 1 and "ForEach-Object" not in source
            and f"$modelFlashOffset = '{offset}'" in source
            and "[ValidateSet('xmodem','xmodem1k')][string]$Protocol = 'xmodem'" in source
            and "'--protocol', $Protocol" in source, "Unexpected flash transfer command")
    ps = shutil.which("powershell.exe") or shutil.which("pwsh")
    if not ps:
        # Compare the full normalized script to the checked-in shared flasher form.
        canonical = (ROOT / "scripts/tiny-wav2letter/flash.ps1").read_text()
        require(source == canonical.replace("0x3BB000", offset), "Flash script differs from canonical form")
        return "strict flasher command and source check"

    filename = str(script)
    if Path(ps).name.lower() == "powershell.exe" and shutil.which("wslpath"):
        filename = subprocess.check_output(["wslpath", "-w", filename], text=True).strip()
    quoted = filename.replace("'", "''")
    command = f'''
$ErrorActionPreference = 'Stop'
$tokens = $null
$errors = $null
$null = [System.Management.Automation.Language.Parser]::ParseFile('{quoted}', [ref]$tokens, [ref]$errors)
if ($errors.Count) {{
    $errors | Out-String | Write-Host
    exit 1
}}
$PSVersionTable.PSVersion.ToString()
'''
    encoded = base64.b64encode(command.encode("utf-16-le")).decode("ascii")
    version = subprocess.check_output([ps, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                                      text=True).strip()
    return f"PowerShell {version} AST parser"


def check_monitor(bundle, mode, fixture):
    (bundle / "mock-uart.bin").write_bytes(fixture)
    captured = subprocess.check_output(
        [sys.executable, "asr_monitor.py", "--port", "COM9", "--baudrate", "921600",
         "--mode", mode, "--duration", ".1", "--out", mode],
        cwd=bundle, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    summary = json.loads((bundle / mode / "summary.json").read_text())
    require(summary["mode_records"] == 1 and not summary["serial_errors"]
            and (bundle / mode / "serial.log").read_bytes() == fixture,
            f"Incorrect {mode} mock UART capture")
    record = summary["telemetry"][f"ASR_{mode.upper()}"][0]
    if mode == "live":
        require(type(record["dc"]) is int and record["dc"] == -12 and
                type(record["clip"]) is int and record["clip"] == 0, "Incorrect signed UART health data")
    else:
        require(record["text"] == "test fixture", "Incorrect fixed UART decode")
    return record, captured


def check_bundle(deployment, offset):
    directory = ROOT / "artifacts" / deployment
    archive = directory / f"grove-v2-{deployment}.zip"
    with tempfile.TemporaryDirectory(prefix="verify-bundle-", dir=directory) as work:
        bundle = Path(work)
        with zipfile.ZipFile(archive) as zipped:
            require(zipped.testzip() is None and set(zipped.namelist()) == MEMBERS and
                    len(zipped.namelist()) == len(MEMBERS), "ZIP CRC or contents failed")
            zipped.extractall(bundle)
        checksums = subprocess.check_output(["sha256sum", "-c", "SHA256SUMS"], cwd=bundle, text=True)
        require(len(checksums.splitlines()) == len(MEMBERS) - 1, "ZIP checksum coverage incomplete")
        manifest = json.loads((bundle / "manifest.json").read_text())
        model_bytes = (bundle / "model.tflite").stat().st_size
        require(manifest["model_flash_offset"] == offset and manifest["model_bytes"] == model_bytes,
                "ZIP manifest flash layout mismatch")
        if deployment == "wav2letter-pruned":
            require(model_bytes == 13798960, "Unexpected full model size")
        for mode in ("fixed", "live"):
            require((bundle / mode / "output.img").read_bytes() == (directory / mode / "output.img").read_bytes(),
                    f"ZIP {mode} image differs from built image")
        parser = check_flasher(bundle / "flash.ps1", offset)
        (bundle / "serial.py").write_text(MOCK_SERIAL)
        fixed, fixed_log = check_monitor(bundle, "fixed", FIXED)
        live, live_log = check_monitor(bundle, "live", LIVE)
    return {
        "archive": str(archive.relative_to(ROOT)),
        "bytes": archive.stat().st_size,
        "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "zip_testzip_is_none": True,
        "sha256sum_check": checksums.splitlines(),
        "flash_syntax": parser,
        "mock_fixed": fixed,
        "mock_live": live,
        "mock_stdout": (fixed_log + live_log).splitlines(),
        "audio_transcript_validation": manifest["audio_transcript_validation"],
    }


def main():
    report = {}
    for deployment, offset in (("tiny-wav2letter", "0x3BB000"), ("wav2letter-pruned", "0x200000")):
        if len(sys.argv) == 2 and sys.argv[1] != deployment:
            continue
        report[deployment] = check_bundle(deployment, offset)
    status = subprocess.check_output(["git", "-C", SDK, "status", "--short"], text=True)
    head = subprocess.check_output(["git", "-C", SDK, "rev-parse", "HEAD"], text=True)
    (OUT / "sdk-status.after").write_text(status)
    require(not status and head == (OUT / "sdk-head.before").read_text(), "Seeed SDK working tree changed")
    report["sdk"] = {"head": head.strip(), "status_short": status}
    formatted = json.dumps(report, indent=2) + "\n"
    if len(sys.argv) == 1:
        (OUT / "package-gate.json").write_text(formatted)
    print(formatted, end="")
    if "wav2letter-pruned" in report:
        require(report["wav2letter-pruned"]["audio_transcript_validation"] == "passed",
                "Full model ZIP manifest audio validation is held")


if __name__ == "__main__":
    main()
