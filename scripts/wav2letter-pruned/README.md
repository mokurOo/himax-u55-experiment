# Grove Vision AI V2 full Wav2Letter ASR

The fixed and live firmware use Arm MLEK 22.02's `wav2letter_pruned_int8.tflite` compiled for the Ethos-U55-64. The compiled model occupies 13,798,960 bytes starting at flash offset `0x200000` and XIP address `0x3A200000`. Each firmware image reserves an 800 KiB TFLM arena.

The fixed image transcribes the embedded `testing_routine.wav` fixture. The live image samples the onboard PDM microphone at 16 kHz. It emits an `ASR_LIVE` record for each one-second hop with RMS, absolute peak, signed mean (`dc`), and the count of samples with magnitude at least 32700 (`clip`). Concatenate the `text` fields in order, preserving spaces. The `window` field contains the whole-window decode. `ASR_READY` reports actual TFLM arena use after initialization.

## Flash and capture on Windows

Extract the full-model ZIP and open PowerShell in that folder. Close other serial tools. The script uses the Windows Python 3 launcher to create a virtual environment and install the serial dependencies.

```powershell
powershell -ExecutionPolicy Bypass -File .\flash.ps1 -Port COM9 -Mode fixed
.\.venv\Scripts\python.exe .\asr_monitor.py --port COM9 --baudrate 921600 --mode fixed --duration 30 --out measurements\fixed
powershell -ExecutionPolicy Bypass -File .\flash.ps1 -Port COM9 -Mode live -SkipModel
.\.venv\Scripts\python.exe .\asr_monitor.py --port COM9 --baudrate 921600 --mode live --duration 30 --out measurements\live
```

Press Reset at the flasher prompt to enter XMODEM. The default `-Protocol xmodem` uses 128-byte packets. Use `-Protocol xmodem1k` for 1024-byte packets if your bootloader supports it. On success the sender prints `xmodem_send bin file result =  True` before sending `y` to reboot. Use `-SkipModel` only after the matching full model is installed at `0x200000`.

Reset the board after the monitor opens to capture initialization. The monitor writes raw UART bytes to `serial.log` and parsed telemetry to `summary.json`.

## Rebuild

Run `scripts/wav2letter-pruned/run.sh` from the workspace. The build and validation scripts share the tiny deployment's firmware and use the full-model profile. The run writes results to `artifacts/wav2letter-pruned` and returns a failure status if any acceptance gate fails. See the bundle manifest for gate status.

The fixed image embeds a LibriSpeech recording (`251-137823-0002.flac`) distributed with Arm MLEK 22.02 under CC BY 4.0. [LibriSpeech](https://www.openslr.org/12/) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
