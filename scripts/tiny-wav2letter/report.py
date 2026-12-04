"""Verify the firmware, bundle, and gate measurements. Print the Markdown report."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

from validate import ARENA_BYTES, BOOT_OFFSET, OUT, ROOT, SOURCE, VELA, WINDOW, read_pcm, require, write_json

SDK = ROOT / "Seeed_Grove_Vision_AI_Module_V2"
GCC = Path(os.environ.get("HIMAX_GCC", Path.home() /
                         "arm-gnu-toolchain-13.3.rel1-x86_64-arm-none-eabi/bin"))


def tool(name, *args):
    return subprocess.check_output([GCC / f"arm-none-eabi-{name}", *args], text=True)


def load(name):
    return json.loads((OUT / name).read_text())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def elf_gate(mode):
    directory = OUT / mode
    elf, image = directory / "firmware.elf", directory / "output.img"
    subprocess.run(["sha256sum", "-c", "SHA256SUMS"], cwd=directory, check=True,
                   stdout=subprocess.DEVNULL)
    size, nm = tool("size", "-A", "-x", elf), tool("nm", "-S", elf)
    sections = [
        (int(address, 16), int(length, 16))
        for length, address in re.findall(r"^\S+\s+(0x[0-9a-f]+)\s+(0x[0-9a-f]+)\s*$", size, re.M)
    ]
    required = ["ethosu_inference_begin", "ethosu_inference_end"]
    if mode == "live":
        required += ["hx_drv_pdm_init", "hx_drv_pdm_dma_lli_transfer"]
    symbols = {}
    for name in required:
        symbol = re.search(rf"^([0-9a-f]+) ([0-9a-f]+) T {name}$", nm, re.M)
        require(symbol, f"{mode} {name} is missing a strong T symbol")
        symbols[name] = {"type": "T", "address": hex(int(symbol[1], 16)), "bytes": int(symbol[2], 16)}
    require(not re.search(r"cis_ov5647|cisdp_|g_wdma[123]_baseaddr", nm, re.I),
            f"{mode} links camera pipeline symbols")
    require(image.stat().st_size < BOOT_OFFSET, f"{mode} image overlaps the model partition")
    report = {"elf_bytes": elf.stat().st_size, "image_bytes": image.stat().st_size,
              "image_sha256": digest(image), "strong_symbols": symbols}
    for label, base, budget in (("itcm", 0x10000000, 256 * 1024), ("dtcm", 0x30000000, 256 * 1024),
                                ("sram", 0x3401F000, 1924 * 1024)):
        resident = [(addr, length) for addr, length in sections if base <= addr < base + budget]
        require(resident and all(addr + length <= base + budget for addr, length in resident),
                f"{mode} {label} section exceeds its memory region")
        consumed = sum(length for _, length in resident)
        require(consumed <= budget, f"{mode} {label} exceeds its memory region")
        report[label] = {"bytes": consumed, "budget_bytes": budget, "unallocated_bytes": budget - consumed}

    def buffer(name, length):
        match = next((line.split() for line in nm.splitlines() if line.endswith(name)), None)
        require(match and len(match) == 4, f"Missing {mode} buffer {name}")
        address, size = (int(value, 16) for value in match[:2])
        require(size == length and address % 32 == 0 and
                0x3401F000 <= address and address + size <= 0x34200000,
                f"Wrong {mode} buffer geometry for {name}")
        return {"address": hex(address), "bytes": size, "alignment": 32}

    report["arena"] = buffer("15arenaE", ARENA_BYTES)
    if mode == "fixed":
        pcm = read_pcm(SOURCE / "testing_routine.wav").tobytes()
        report["pcm"] = buffer("L5kClipE", len(pcm))
        with tempfile.TemporaryDirectory(prefix="verify-pcm-", dir=OUT) as work:
            dump = Path(work) / "pcm.bin"
            tool("objcopy", "--dump-section", f".algo={dump}", elf, Path(work) / "copy.elf")
            require(pcm == dump.read_bytes(), "Fixed ELF PCM differs from cached WAV")
    else:
        report["pdm_ring"] = buffer("4ringE", 16 * 8000)
        report["snapshot"] = buffer("8snapshotE", WINDOW * 2)
    write_json(directory / "gate.json", report)
    return report


def check_zip():
    archive = OUT / "grove-v2-tiny-wav2letter.zip"
    with tempfile.TemporaryDirectory(prefix="check-bundle-", dir=OUT) as work:
        with zipfile.ZipFile(archive) as bundle:
            require(bundle.testzip() is None, "ZIP CRC validation failed")
            bundle.extractall(work)
        subprocess.run(["sha256sum", "-c", "SHA256SUMS"], cwd=work, check=True,
                       stdout=subprocess.DEVNULL)
        require(digest(Path(work) / "model.tflite") == digest(VELA), "ZIP model mismatch")
        for mode in ("fixed", "live"):
            require(digest(Path(work) / mode / "output.img") == digest(OUT / mode / "output.img"),
                    f"ZIP {mode} image mismatch")
    return archive


def main():
    vela, parity = load("vela/gate.json"), load("fvp/parity.json")
    audio, alif = load("fvp/audio.json"), load("host/alif-parity.json")
    firmware = {mode: elf_gate(mode) for mode in ("fixed", "live")}
    archive = check_zip()
    subprocess.run(["sha256sum", "-c", "SHA256SUMS"], cwd=SOURCE, check=True,
                   stdout=subprocess.DEVNULL)
    status = subprocess.check_output(["git", "-C", SDK, "status", "--short"])
    head = subprocess.check_output(["git", "-C", SDK, "rev-parse", "HEAD"])
    (OUT / "sdk-status.after").write_bytes(status)
    require(status == (OUT / "sdk-status.before").read_bytes() == b"", "SDK Git status changed or is dirty")
    require(head == (OUT / "sdk-head.before").read_bytes(), "SDK Git HEAD changed")
    require(vela["cpu_operators"] == 0 and vela["sram_kib"] <= 400 and
            vela["npu_offload_percent"] == 100 and digest(VELA) == vela["model_sha256"], "Vela gate failed")
    require(parity["raw_outputs_identical"] and parity["max_abs_int8_diff"] == 0 and
            parity["npu_active_cycles"] > 0, "Reference FVP gate failed")
    for name, result in audio.items():
        require(all(w["fvp_vs_cpu"]["raw_outputs_identical"] and w["npu_active_cycles"] > 0
                    for w in result["windows"]), f"{name} CPU/FVP audio parity failed")
    fixture = audio["testing_routine"]
    require(fixture["fvp"]["text"] == fixture["cpp_fvp"]["text"] == fixture["cpp_stitched_decoder"],
            "C++ firmware frontend transcript parity failed")
    for data in [w["cpp_vs_python_ifm"] for w in fixture["windows"]] + [alif["alif_host_vs_python_ifm"]]:
        require(data["max_abs_int8_diff"] <= 1 and data["mean_abs_int8_diff"] <= .03,
                "Frontend parity tolerance failed")
    host_stats = alif["alif_host_vs_python_ifm"]
    alif_matches = alif["alif_ifm_cpu_decode"] == alif["python_ifm_fvp_decode"]
    exact_clips = all(result["fvp"]["character_error_rate"] == 0 for result in audio.values())
    readiness = "Pending physical board verification" if exact_clips and alif_matches else "Held on audio accuracy"

    lines = [
        "# Grove Vision AI V2 Tiny Wav2Letter gate report",
        "",
        f"Deployment sign-off **{readiness}.**",
        "",
        "## Phase 1",
        "",
        f"- Gate 1A passed with Vela {vela['vela_version']}, 0 CPU operators, {vela['npu_operators']} "
        f"NPU operators ({vela['npu_offload_percent']}% offload), {vela['sram_kib']:.2f} KiB SRAM and "
        f"{vela['off_chip_flash_kib']:.2f} KiB off-chip flash. The single ethos-u custom-op model is "
        f"{vela['model_bytes']:,} bytes at offset {vela['flash_offset']} through {vela['flash_end_exclusive']} "
        f"(exclusive). [Vela model]({VELA}) · [Compiler log]({OUT / 'vela/compile.log'})",
        f"- Gate 1B passed. Corstone-300 H64 produced {parity['npu_active_cycles']:,} active cycles and "
        f"matched all {parity['values']:,} reference logits. "
        f"max_abs_int8_diff = {parity['max_abs_int8_diff']} and raw_outputs_identical = true. "
        f"[Parity JSON]({OUT / 'fvp/parity.json'})",
        f"- Cached model, reference tensors, labels and WAV files passed SHA-256 checks. "
        f"[Source checksums]({SOURCE / 'SHA256SUMS'})",
        "- The local Alif checkout keeps the application in source/app/use_case/alif_asr and the Wav2Letter "
        "frontend in source/lib/mlek/use_case/asr. The tiny_asr entry supplies the model and reference tensors. "
        "Alif and MLEK 22.02 agree on 512-sample periodic Hann frames, a 160-sample stride, 128 Slaney "
        "mel bands, 13 MFCCs, 9-tap deltas, 98 input context frames per side, and CTC blank 28. "
        "The exact model window is 47,712 samples (2.982 s). Missing frames receive the MFCC of silence coefficient by coefficient to account for Alif Array2d storage.",
        "- The published Tiny model uses centered Librosa MFCCs during training. The requested "
        "MLEK/Alif frontend uses whole, left-aligned frames with valid delta convolution. "
        "[Pinned Arm model card](https://raw.githubusercontent.com/Arm-Examples/ML-zoo/61e9a318a3e9333fd89fe43f9fd7a83ab1eb8171/models/speech_recognition/tiny_wav2letter/tflite_pruned_int8/README.md) "
        "· [Pinned Arm training frontend](https://raw.githubusercontent.com/Arm-Examples/ML-zoo/61e9a318a3e9333fd89fe43f9fd7a83ab1eb8171/models/speech_recognition/tiny_wav2letter/tflite_int8/recreate_code/preprocessing.py)",
        "",
        "| Fixture | Ground truth | FVP and CPU decode | Character similarity | WER |",
        "| --- | --- | --- | ---: | ---: |",
    ]
    for name, result in audio.items():
        metric = result["fvp"]
        lines.append(f"| {name}.wav | {result['ground_truth']} | `{metric['text']}` | "
                     f"{metric['character_similarity']:.2%} | {metric['word_error_rate']:.2%} |")
    lines += [
        "",
        f"Both clips ran two FVP windows. All four windows matched CPU logits byte-for-byte and each "
        f"recorded {fixture['windows'][0]['npu_active_cycles']:,} NPU active cycles. "
        f"[Audio JSON]({OUT / 'fvp/audio.json'})",
        "",
        "The firmware's host C++ frontend matched Python with maximum INT8 differences of "
        f"{', '.join(str(w['cpp_vs_python_ifm']['max_abs_int8_diff']) for w in fixture['windows'])} "
        f"across the two testing-routine windows. Its FVP logits and greedy CTC text matched Python. "
        f"[Host binary]({OUT / 'host/asr-host'})",
        "",
        f"The unmodified Alif scalar host frontend differed by a maximum of {host_stats['max_abs_int8_diff']} LSB "
        f"in {host_stats['different_values']} of {host_stats['values']:,} inputs for the first testing-routine "
        f"window (mean {host_stats['mean_abs_int8_diff']:.6f} LSB). Alif decoded "
        f"\"{alif['alif_ifm_cpu_decode']}\". The firmware/Python decoded "
        f"\"{alif['python_ifm_fvp_decode']}\". [Unmodified Alif parity JSON]({OUT / 'host/alif-parity.json'})",
    ]
    if (OUT / "host/diagnosis.json").is_file():
        lines += ["", "A CPU-only diagnostic with the full Alif Wav2Letter model gave closer transcripts on "
                  "both fixtures. A centered-MFCC experiment with the required Tiny model retained substantial "
                  f"errors. [Diagnostic JSON]({OUT / 'host/diagnosis.json'})"]
    lines += [
        "",
        "## Gates 2 and 3",
        "",
        "| Image | ITCM bytes | DTCM bytes including heap and stack | SRAM bytes | SRAM unallocated | Image bytes |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for mode, data in firmware.items():
        lines.append(f"| {mode} | {data['itcm']['bytes']:,} | {data['dtcm']['bytes']:,} | "
                     f"{data['sram']['bytes']:,} | {data['sram']['unallocated_bytes']:,} | {data['image_bytes']:,} |")
    lines += [
        "",
        "Both images passed ELF memory and strong-symbol checks with a 512 KiB SRAM arena. The fixed PCM "
        "is 100,160 bytes in read-only boot-loaded SRAM. The live image includes a 128,000-byte DMA ring "
        "aligned to 32 bytes and a 95,424-byte snapshot. The default live hop is 1.0 s. The optional RMS gate "
        "is disabled in the packaged image.",
        "",
    ]
    for mode, data in firmware.items():
        names = ", ".join(f"{name} at {sym['address']}" for name, sym in data["strong_symbols"].items())
        lines.append(f"- {mode} strong T symbols include {names}. [ELF]({OUT / mode / 'firmware.elf'}) "
                     f"· [Image]({OUT / mode / 'output.img'}) · [ELF gate]({OUT / mode / 'gate.json'})")
    lines += [
        "",
        "## Gate 4 and board status",
        "",
        f"- ZIP CRC and extracted SHA-256 checks passed. ZIP SHA-256 is {digest(archive)}. "
        f"[Windows ZIP]({archive}) · [Checksum results]({OUT / 'zip-checksums.log'})",
        f"- Seeed SDK Git status is clean and matches baseline. HEAD is {head.decode().strip()}. "
        f"[Isolated SDK staging]({OUT / 'sdk-source'})",
        "- The SDK's XMODEM sender accepts flash offset 0x3BB000 as the first address in the --model argument.",
    ]
    monitor = OUT / "monitor-test"
    if (monitor / "mock-capture.log").is_file():
        lines.append("- Fragmented mock UART captures preserved raw bytes and produced the requested JSON "
                     f"for both modes. [Mock capture checks]({monitor / 'mock-capture.log'})")
    windows = monitor / "windows-powershell.log"
    if windows.is_file() and "Windows PowerShell parser passed" in windows.read_text():
        lines.append(f"- Windows PowerShell parsed the flash script. [PowerShell check]({windows})")
    dependencies = monitor / "windows-missing-dependency.log"
    if dependencies.is_file() and "Install serial dependencies" in dependencies.read_text():
        lines.append("- Windows Python handled a missing serial dependency with an install message. "
                     f"[Dependency check]({dependencies})")
    if windows.is_file() and "COM9" in windows.read_text().splitlines():
        lines.append("- Windows enumerated COM9. Board firmware and mic capture remain unverified.")
    lines += [
        "- Physical verification is pending on COM9. Check boot and XIP mapping, 400 MHz CPU and NPU clocks, "
        "921600-baud framing, the four PMU groups, PDM sample cadence, continuous DMA wrap, and live latency.",
        "",
    ]
    document = "\n".join(lines)
    (OUT / "codex_report.md").write_text(document)
    print(document)
    return 0 if exact_clips and alif_matches else 1


if __name__ == "__main__":
    sys.exit(main())
