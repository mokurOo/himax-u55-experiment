"""Build and verify the Grove Vision AI V2 Windows flash/capture ZIP."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import zipfile

from deployment import ARENA_BYTES, BOOT_OFFSET, DEPLOYMENT, FLASH_BYTES, FULL_MODEL, HERE, OUT, PROJECT, ROOT, VELA

SDK = ROOT / "Seeed_Grove_Vision_AI_Module_V2"
ARCHIVE = OUT / f"grove-v2-{DEPLOYMENT}.zip"


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    payload = {
        "model.tflite": VELA,
        "fixed/output.img": OUT / "fixed/output.img",
        "live/output.img": OUT / "live/output.img",
        "requirements.txt": SDK / "xmodem/requirements.txt",
        "flash.ps1": PROJECT / "flash.ps1",
        "asr_monitor.py": HERE / "asr_monitor.py",
        "README.md": PROJECT / "README.md",
    }
    model_bytes = payload["model.tflite"].stat().st_size
    if BOOT_OFFSET + model_bytes >= FLASH_BYTES or any(
            payload[f"{mode}/output.img"].stat().st_size >= BOOT_OFFSET for mode in ("fixed", "live")):
        raise ValueError("Model or firmware exceeds flash partition")
    hashes = {name: sha256(path) for name, path in payload.items()}
    sender = (SDK / "xmodem/xmodem_send.py").read_text()
    result = '    print("xmodem_send bin file result = ",ret)\n'
    if sender.count(result) != 1:
        raise RuntimeError("SDK sender result handling changed")
    sender = sender.replace(result, result + "    if not ret:\n        sys.exit(1)\n")
    sender_bytes = sender.encode()
    hashes["xmodem_send.py"] = hashlib.sha256(sender_bytes).hexdigest()
    audio = json.loads((OUT / "fvp/audio.json").read_text())
    similarities = {name: clip["fvp"]["character_similarity"] for name, clip in audio.items()}
    if FULL_MODEL:
        routine = audio["testing_routine"]
        audio_passed = (
            similarities.keys() == {"testing_routine", "i_tell_you"}
            and all(value >= .85 for value in similarities.values())
            and all(clip["windows"] and all(
                window["fvp_vs_cpu"]["max_abs_int8_diff"] == 0 and window["npu_active_cycles"] > 0
                for window in clip["windows"]) for clip in audio.values())
            and len(routine["windows"]) == 2
            and all(window["cpp_vs_python_ifm"]["max_abs_int8_diff"] == 0 and
                    window["cpp_fvp_vs_python_fvp"]["max_abs_int8_diff"] == 0
                    for window in routine["windows"])
            and routine["cpp_stitched_decoder"] == routine["fvp"]["text"]
        )
    else:
        alif = json.loads((OUT / "host/alif-parity.json").read_text())
        audio_passed = (all(value == 1 for value in similarities.values()) and
                        alif["alif_ifm_cpu_decode"] == alif["python_ifm_fvp_decode"])
    manifest = {
        "board": "Seeed Grove Vision AI Module V2",
        "sdk_commit": subprocess.check_output(["git", "-C", SDK, "rev-parse", "HEAD"],
                                              text=True).strip(),
        "vela_version": "5.2.0",
        "model_flash_offset": f"0x{BOOT_OFFSET:X}",
        "model_xip_address": f"0x{0x3A000000 + BOOT_OFFSET:X}",
        "model_bytes": model_bytes,
        "serial_baudrate": 921600,
        "live_sample_rate": 16000,
        "files": hashes.copy(),
        "audio_character_similarity": similarities,
        "audio_transcript_validation": "passed" if audio_passed else "deployment held",
        "board_validation": "Requires physical board serial capture",
    }
    if FULL_MODEL:
        vela = json.loads((OUT / "vela/gate.json").read_text())
        manifest.update(arena_bytes=ARENA_BYTES, vela_deployment_gate="passed" if vela["passed"] else "failed")
    manifest_bytes = (json.dumps(manifest, indent=2) + "\n").encode()
    hashes["manifest.json"] = hashlib.sha256(manifest_bytes).hexdigest()
    checksums = "".join(f"{hashes[name]}  {name}\n" for name in sorted(hashes))
    with tempfile.TemporaryDirectory(prefix="verify-zip-", dir=OUT) as work:
        staged = Path(work) / ARCHIVE.name
        with zipfile.ZipFile(staged, "w", zipfile.ZIP_DEFLATED) as archive:
            for target, source in sorted(payload.items()):
                archive.write(source, target)
            archive.writestr("xmodem_send.py", sender_bytes)
            archive.writestr("manifest.json", manifest_bytes)
            archive.writestr("SHA256SUMS", checksums)
        extracted = Path(work) / "extracted"
        with zipfile.ZipFile(staged) as archive:
            bad_member = archive.testzip()
            if bad_member is not None or set(archive.namelist()) != hashes.keys() | {"SHA256SUMS"}:
                raise RuntimeError(f"ZIP validation failed ({bad_member})")
            archive.extractall(extracted)
        check = subprocess.check_output(["sha256sum", "-c", "SHA256SUMS"], cwd=extracted, text=True)
        (OUT / "zip-checksums.log").write_text(check)
        print(check, end="")
        staged.replace(ARCHIVE)
    print(ARCHIVE)


if __name__ == "__main__":
    main()
