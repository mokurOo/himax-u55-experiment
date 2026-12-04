# Grove Vision AI V2 Wav2Letter ASR

The two WE2 images use the same Ethos-U55 model at flash offset `0x3BB000` (XIP address `0x3A3BB000`). `fixed` runs the embedded LibriSpeech fixture through the entire ASR pipeline. `live` captures the onboard PDM microphone at 16 kHz and emits one CTC segment per second with 980 ms of model right context. The `window` field contains a whole-window decode for debugging. The `text` field contains the next streaming segment. Concatenate these segments in order, preserving spaces.

The images are for evaluation. See `manifest.json` for the model's measured agreement with the fixture transcripts and the deployment status.

## Flash and capture on Windows

Extract the ZIP, open PowerShell in the extracted folder, and close any other serial monitor. Install Python 3 with the Windows `py` launcher. The flash script creates a virtual environment and installs the dependencies.

```powershell
powershell -ExecutionPolicy Bypass -File .\flash.ps1 -Port COM9 -Mode fixed
.\.venv\Scripts\python.exe .\asr_monitor.py --port COM9 --baudrate 921600 --mode fixed --duration 30 --out measurements\fixed
powershell -ExecutionPolicy Bypass -File .\flash.ps1 -Port COM9 -Mode live -SkipModel
.\.venv\Scripts\python.exe .\asr_monitor.py --port COM9 --baudrate 921600 --mode live --duration 30 --out measurements\live
```

Press Reset at the flasher prompt to enter XMODEM. Open the monitor and reset the board to capture startup clocks and model initialization. Use `-SkipModel` when the matching model is already installed. Remove it for a first-time live installation. The SDK sends the offset with `--model ".\model.tflite 0x3BB000 0x00000"`.

Capture saves the original UART bytes in `serial.log` and telemetry in `summary.json`. Check `WE2_CLOCK` for CPU and NPU clocks of 400 MHz and `WE2_PMU` for groups 0–3 with positive group-0 active cycles. In fixed mode, compare the repeated decoded text to `"this isn't part of your testing routine is it"`. In live mode, speak a short phrase and check the audio level, text, and timing on successive windows. The initial capture buffers three seconds, then processes at the one-second hop. PMU groups rotate across invocations.

The fixed image embeds `testing_routine.wav` from LibriSpeech (`251-137823-0002.flac`), distributed with Arm MLEK 22.02 under CC BY 4.0. [LibriSpeech](https://www.openslr.org/12/) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
