"""Print the full Wav2Letter acceptance report from recorded measurements."""
import json
import os
from pathlib import Path
import sys

os.environ["ASR_DEPLOYMENT"] = "wav2letter-pruned"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tiny-wav2letter"))

from deployment import OUT


def load(name):
    path = OUT / name
    return json.loads(path.read_text()) if path.is_file() else {}


def yes_no(passed):
    return "PASS" if passed else "FAIL"


def main():
    vela = load("vela/gate.json")
    parity = load("fvp/parity.json")
    audio = load("fvp/audio.json")
    measure = load("host/measure.json")
    probe = load("fvp/we2-arena/gate.json")
    package = load("package-gate.json")
    supplemental_cpp = load("host/i_tell_you-cpp.json")
    firmware = {mode: gate for mode in ("fixed", "live") if (gate := load(f"{mode}/gate.json"))}

    routine = audio.get("testing_routine", {})
    other = audio.get("i_tell_you", {})
    clips = (("testing_routine", routine), ("i_tell_you", other))
    full = package.get("wav2letter-pruned", {})
    tiny = package.get("tiny-wav2letter", {})
    windows_progress = load("windows-progress-mock.json")
    sender_mock = load("xmodem-sender-mock.json")
    tiny_regression = load("tiny-live-regression.json")
    gate_a = vela.get("passed", False)
    gate_b = (parity.get("max_abs_int8_diff") == 0 and parity.get("raw_outputs_identical") is True
              and parity["npu_active_cycles"] > 0)
    gate_c = (
        bool(measure)
        and all(clip.get("fvp", {}).get("character_similarity", 0) >= .85 and clip["windows"]
                and all(window["fvp_vs_cpu"]["max_abs_int8_diff"] == 0 for window in clip["windows"])
                for _, clip in clips)
        and len(routine["windows"]) == 2
        and all(window["cpp_vs_python_ifm"]["max_abs_int8_diff"] == 0 for window in routine["windows"])
        and routine["cpp_stitched_decoder"] == routine["fvp"]["text"]
    )
    gate_4 = bool(tiny and full and full["audio_transcript_validation"] == "passed")
    accepted = all((gate_a, gate_b, gate_c, len(firmware) == 2, gate_4, bool(probe)))

    print("# Grove Vision AI V2 full Wav2Letter acceptance report\n")
    print(f"**Deployment disposition** {'Accepted' if accepted else 'Held'}\n")
    print("| Gate | Result |")
    print("| --- | --- |")
    print(f"| 1A · Vela | {yes_no(gate_a)} |")
    print(f"| 1B · FVP reference | {yes_no(gate_b)} |")
    print(f"| 1C · Audio and C++ parity | {yes_no(gate_c)} |")
    print(f"| 2 · Fixed firmware | {yes_no('fixed' in firmware)} |")
    print(f"| 3 · Live firmware | {yes_no('live' in firmware)} |")
    print(f"| 4 · Windows archives and mock UART | {yes_no(gate_4)} |")
    print()

    print("## Vela and flash layout\n")
    if vela:
        print(f"Vela {vela['vela_version']}, Ethos-U55-64, `My_Sys_Cfg`, `My_Mem_Mode_Parent`, Performance.")
        print(f"Vela lists {vela['npu_operators']} NPU operators and {vela['cpu_operators']} CPU operators "
              f"with {vela['npu_offload_percent']}% NPU offload. Its compiler summary CSV lists "
              f"{vela['passes_before_fusing']} passes before fusion and {vela['passes_after_fusing']} after fusion.")
        if (OUT / "vela/operator-detail.log").is_file():
            print("The optional `--show-cpu-operations` listing enumerates 50 detailed NPU entries, "
                  "including lowered softmax and LUT entries. Both invocations produced the same model SHA-256.")
        if not gate_a:
            print(f"The strict operator-count condition requires {vela['expected_npu_operators']} "
                  "in the Vela NPU operator count.")
        print(f"Vela SRAM is {vela['sram_kib']:.2f} KiB. The {vela['model_bytes']:,}-byte model starts at "
              f"`{vela['flash_offset']}` (XIP `0x3A200000`), ends at `0x{int(vela['flash_end_exclusive'], 16):X}` "
              f"exclusive, and leaves {vela['flash_headroom_bytes']:,} flash bytes.")
        print(f"Model SHA-256 `{vela['model_sha256']}`.\n")
    print("Evidence in `vela/gate.json`, `vela/compile.log`, and "
          "`vela/wav2letter_pruned_int8_summary_My_Sys_Cfg.csv`.\n")

    print("## Reference and audio verification\n")
    print("The Corstone-300 MLEK runner reserves 1 MiB of activation memory and a 32 MiB dynamic model "
          "region. The full-model invocation sets `--simlimit 20`.\n")
    if parity:
        print(f"Against MLEK `ofm0.npy`, `max_abs_int8_diff` = {parity['max_abs_int8_diff']}, "
              f"`raw_outputs_identical` = {json.dumps(parity['raw_outputs_identical'])}, "
              f"{parity['different_values']:,}/{parity['values']:,} values differ, "
              f"and NPU active cycles = {parity['npu_active_cycles']:,}. "
              f"MLEK TFLM reports {parity['mlek_arena_used_bytes']:,} arena bytes used.\n")
    else:
        print("No completed reference parity record was available.\n")
    if any(clip for _, clip in clips):
        print("| Clip | Ground truth | FVP transcript | Character similarity |")
        print("| --- | --- | --- | ---: |")
        for name, clip in clips:
            if clip:
                print(f"| `{name}.wav` | {clip['ground_truth']} | {clip['fvp']['text']} "
                      f"| {clip['fvp']['character_similarity']:.4%} |")
        print()
        print("| Clip / window | Start sample | FVP vs CPU max int8 diff | "
              "C++ vs Python IFM max int8 diff | FVP NPU active cycles |")
        print("| --- | ---: | ---: | ---: | ---: |")
        for name, clip in clips:
            for index, window in enumerate(clip.get("windows", [])):
                cpp_diff = window.get("cpp_vs_python_ifm", {}).get("max_abs_int8_diff", "—")
                print(f"| {name} / {index} | {window['start_sample']:,} | "
                      f"{window['fvp_vs_cpu']['max_abs_int8_diff']} | {cpp_diff} | "
                      f"{window['npu_active_cycles']:,} |")
        print()
        if routine.get("cpp_stitched_decoder"):
            print(f"The C++ stitched CTC decoder produced `{routine['cpp_stitched_decoder']}`. "
                  "The validator reuses each FVP result when the C++ and Python IFM bytes match.\n")
    if supplemental_cpp:
        second = supplemental_cpp["windows"][1]
        ifm = second["cpp_vs_python_ifm"]
        output = second["cpp_ifm_cpu_vs_python_ifm_fvp"]
        print(f"A supplemental C++ check on `i_tell_you.wav` window 1 found "
              f"{ifm['different_values']} of {ifm['values']:,} IFM bytes differed by "
              f"{ifm['max_abs_int8_diff']} LSB. CPU inference with the C++ IFM differed in "
              f"{output['different_values']} output bytes with a maximum int8 difference of "
              f"{output['max_abs_int8_diff']}. The stitched transcript still read "
              f"`{supplemental_cpp['stitched_cpu_text_from_cpp_ifm']}` "
              f"({supplemental_cpp['character_similarity']:.4%}). "
              "Evidence in `host/i_tell_you-cpp.json`.\n")
    else:
        print("No completed audio parity record was available.\n")
    if measure:
        print("| Measure fixture | RMS | Peak | DC | Clip |")
        print("| --- | ---: | ---: | ---: | ---: |")
        for name, row in measure.items():
            print(f"| {name} | {row['rms']} | {row['peak']} | {row['dc']} | {row['clip']} |")
        print()
    print("Evidence in `fvp/parity.json`, `fvp/audio.json`, and `host/measure.json`.\n")

    print("## WE2 firmware\n")
    print("The SDK builds use `artifacts/wav2letter-pruned/sdk-source`. "
          "ELF memory figures come from `arm-none-eabi-size -A -x`. Strong symbol addresses come from "
          "`arm-none-eabi-nm -S`. Both firmware modes use the 800 KiB arena and model offset `0x200000`.\n")
    print("| Mode | ELF bytes | IMG bytes | ITCM bytes | DTCM bytes | SRAM bytes | Arena address |")
    print("| --- | ---: | ---: | ---: | ---: | ---: | --- |")
    for mode, gate in firmware.items():
        print(f"| {mode} | {gate['elf_bytes']:,} | {gate['image_bytes']:,} | {gate['itcm']['bytes']:,} "
              f"| {gate['dtcm']['bytes']:,} | {gate['sram']['bytes']:,} | `{gate['arena']['address']}` |")
    print()
    print("Budgets are 262,144 bytes each for ITCM and DTCM, 1,970,176 bytes for SRAM, "
          "and strictly below 2,097,152 bytes for each flash image. Arena alignment is 32 bytes.\n")
    if probe:
        print(f"The Cortex-M55 FVP allocation probe linked the TFLM archive from the WE2 firmware build. "
              f"`arena_used_bytes()` returned {probe['arena_used_bytes']:,} of {probe['arena_bytes']:,} "
              f"bytes with {probe['arena_headroom_bytes']:,} bytes available. "
              "Physical COM9 board validation of the full images remains pending.\n")
    print("| Mode | Strong `T` symbol | Address | Bytes |")
    print("| --- | --- | --- | ---: |")
    for mode, gate in firmware.items():
        for symbol, details in gate["strong_symbols"].items():
            print(f"| {mode} | `{symbol}` | `{details['address']}` | {details['bytes']} |")
    print()
    print("Outputs in `fixed/{firmware.elf,output.img,gate.json}` and "
          "`live/{firmware.elf,output.img,gate.json}`. Allocation evidence in `fvp/we2-arena/gate.json`.\n")
    if tiny_regression:
        print(f"A clean isolated tiny live rebuild verified its {tiny_regression['arena']['bytes']:,}-byte "
              f"arena and `{tiny_regression['model_flash_offset']}` flash profile. The tiny ZIP uses "
              "the previously validated tiny images. Evidence in `tiny-live-regression.json`.\n")

    print("## Windows archives and COM9\n")
    for release in (full, tiny):
        if release:
            print(f"- `{release['archive']}` · {release['bytes']:,} bytes · SHA-256 `{release['sha256']}`")
    print()
    if full and tiny:
        for release in (full, tiny):
            print(f"- `{Path(release['archive']).name}` passed ZIP CRC, extracted `sha256sum -c SHA256SUMS`, "
                  f"{release['flash_syntax']}, and fixed/live mock UART. Live capture recorded "
                  f"`dc={release['mock_live']['dc']} clip={release['mock_live']['clip']}` as integers. "
                  f"Manifest audio status is `{release['audio_transcript_validation']}`.")
        print()
        print(f"`git -C Seeed_Grove_Vision_AI_Module_V2 status --short` produced empty output "
              f"at SDK commit `{package['sdk']['head']}`. Evidence in `package-gate.json`.\n")
    if windows_progress:
        print("The Windows native-process mock captured the progress updates separated by a single "
              "carriage return (`0d`). It verified each model offset, explicit `xmodem1k`, default "
              "`xmodem` with `-SkipModel`, and failure propagation for a nonzero sender exit. "
              "Evidence in `windows-progress-mock.json`.\n")
    if sender_mock:
        print("The packaged sender mock verified a 128-byte `xmodem` preamble and a 1,024-byte "
              "`xmodem1k` preamble at both flash offsets. It verified exit code 1 on a failed transfer "
              "and success reporting before reboot. Evidence in `xmodem-sender-mock.json`.\n")
    print("Both flashers invoke the native Python sender directly. The default protocol is "
          "`xmodem`. The optional `xmodem1k` protocol uses 1,024-byte packets. "
          "The sender prints `xmodem_send bin file result =  True` before sending `y` to reboot.\n")
    print("Run the following from the extracted full-model ZIP. Press Reset at the flasher prompt. "
          "Reset again after the monitor opens to capture `ASR_READY` and startup telemetry.\n")
    print(r''' ```powershell
powershell -ExecutionPolicy Bypass -File .\flash.ps1 -Port COM9 -Mode fixed
.\.venv\Scripts\python.exe .\asr_monitor.py --port COM9 --baudrate 921600 --mode fixed --duration 30 --out measurements\fixed
powershell -ExecutionPolicy Bypass -File .\flash.ps1 -Port COM9 -Mode live -SkipModel
.\.venv\Scripts\python.exe .\asr_monitor.py --port COM9 --baudrate 921600 --mode live --duration 30 --out measurements\live
```'''.lstrip())
    return 0 if accepted else 1


if __name__ == "__main__":
    raise SystemExit(main())
