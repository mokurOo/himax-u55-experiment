"""Prepare an independent WE2 SDK copy for the selected ASR firmware."""
import argparse
import json
import shutil
from pathlib import Path

from validate import ARENA_BYTES, BOOT_OFFSET, OUT, ROOT, SOURCE, VELA, WINDOW, read_pcm

SDK = ROOT / "Seeed_Grove_Vision_AI_Module_V2/EPII_CM55M_APP_S"
SCENARIO = Path("app/scenario_app/tflm_yolov8_pose")
HERE = Path(__file__).resolve().parent


def stage_sdk():
    destination = OUT / "sdk-source"
    if not (destination / ".asr-staged").is_file():
        if destination.exists():
            raise RuntimeError(f"Existing incomplete SDK staging directory {destination}")
        pending = OUT / "sdk-source.pending"
        shutil.copytree(SDK, pending, ignore=shutil.ignore_patterns(".git", "obj_*"))
        scenario = pending / SCENARIO
        for path in scenario.iterdir():
            if path.name in {"TFLM_yolov8_pose_S_only.ld", "drv_user_defined.mk",
                             "hardfault_handler.c", "tflm_yolov8_pose.mk"}:
                continue
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
        mk = scenario / "tflm_yolov8_pose.mk"
        makefile = mk.read_text().splitlines()
        makefile = [line for line in makefile if not line.strip().startswith((
            "APPL_DEFINES += -DEVT_DATAPATH", "APPL_DEFINES += -DUART_SEND_ALOGO_RESEULT",
            "EVENTHANDLER_SUPPORT", "CIS_SUPPORT_INAPP",
        ))]
        mk.write_text("\n".join(makefile).replace(
            "pwrmgmt sensordp tflmtag2412_u55tag2411 spi_ptl spi_eeprom hxevent img_proc",
            "pwrmgmt tflmtag2412_u55tag2411 spi_eeprom cmsis_dsp",
        ) + "\n")
        linker = scenario / "TFLM_yolov8_pose_S_only.ld"
        source = linker.read_text().replace("__HEAP_SIZE = 0x2D000;", "__HEAP_SIZE = 0x4000;")
        source = source.replace("* (.rodata.g_person_detect_model_data)", "*(.asr_pcm)")
        source = source.replace("*(.bss.NoInit*)", "*(.bss.NoInit*)\n        *(.asr_workspace)")
        linker.write_text(source)
        (scenario / "tflm_yolov8_pose.h").write_text("#pragma once\nint tflm_yolov8_pose_app(void);\n")
        (pending / ".asr-staged").touch()
        pending.rename(destination)
    return destination / SCENARIO


def prepare(mode, hop_slots, rms_threshold):
    if hop_slots not in (2, 4) or not 0 <= rms_threshold <= 32768:
        raise ValueError("Use 2 or 4 hop slots and a PCM16 RMS threshold in 0–32768")
    scenario = stage_sdk()
    for path in (HERE / "firmware").iterdir():
        shutil.copy2(path, scenario / path.name)
    alphabet = "".join((SOURCE / "labels_wav2letter.txt").read_text().splitlines())
    (scenario / "labels.inc").write_text(json.dumps(alphabet) + "\n")
    (scenario / "asr_config.h").write_text(
        f"#pragma once\n#define ASR_LIVE_MODE {int(mode == 'live')}\n"
        f"#define ASR_HOP_SLOTS {hop_slots}U\n#define ASR_RMS_THRESHOLD {rms_threshold}U\n"
        f"#define ASR_MODEL_FLASH_OFFSET {BOOT_OFFSET:#x}U\n#define ASR_ARENA_BYTES {ARENA_BYTES}U\n"
        f"#define ASR_MODEL_BYTES {VELA.stat().st_size}U\n")
    if mode == "fixed":
        clip = read_pcm(SOURCE / "testing_routine.wav")
        if len(clip) < WINDOW:
            raise RuntimeError("Fixed PCM must cover at least one full model window")
        with (scenario / "fixed_pcm.inc").open("w") as stream:
            for start in range(0, len(clip), 16):
                stream.write(", ".join(str(value) for value in clip[start:start + 16]) + ",\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("fixed", "live"))
    parser.add_argument("--hop-slots", type=int, default=4, help="Live hop in units of 250 ms (2 or 4)")
    parser.add_argument("--rms-threshold", type=int, default=0, help="PCM16 RMS silence threshold")
    args = parser.parse_args()
    prepare(args.mode, args.hop_slots, args.rms_threshold)
