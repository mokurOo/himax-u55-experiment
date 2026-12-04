"""Compare the Tiny model with a centered-MFCC diagnostic and a full-model control."""
import json
from pathlib import Path

import numpy as np
from validate import (CLASSES, CLIPS, FRAME, FRAMES, INPUT_SHAPE, OUT, ROWS, SOURCE,
                      STRIDE, WINDOW, cpu_runner, decode, frontend, labels, ranges,
                      read_pcm, tables, write_json)
from scipy.signal import savgol_filter

meta = json.loads((OUT/"vela/gate.json").read_text())
tiny, (scale, zero) = cpu_runner(meta)
alif = Path.home() / "documents/CMSIS_examples/alif_ml-embedded-evaluation-kit"
full, (full_scale, full_zero) = cpu_runner(meta, alif / "resources_downloaded/asr/wav2letter_pruned_int8.tflite", False)
window, weights, dct = tables()

def training_features(pcm, global_db):
    x = np.pad(pcm, (FRAME//2, FRAME//2)).astype(np.float32) / 32768
    frames = np.lib.stride_tricks.sliding_window_view(x, FRAME)[::STRIDE]
    spectrum = np.fft.rfft(frames * window)
    energies = (np.abs(spectrum[:, :-1]) ** 2) @ weights.T
    db = 10 * np.log10(np.maximum(1e-10, energies))
    volume = db.max() if global_db else db.max(axis=1, keepdims=True)
    mfcc = np.maximum(db, volume - 80) @ dct.T
    blocks = [mfcc] + [savgol_filter(mfcc, 9, 1 if order == 1 else 2,
                                    deriv=order, axis=0) for order in (1, 2)]
    features = np.concatenate([(b - b.mean()) / b.std() for b in blocks], axis=1)
    features = np.pad(features[:FRAMES], ((0, max(0, FRAMES-len(features))), (0,0)))
    return np.clip(np.rint(features / scale + zero), -128, 127).astype(np.int8)

def transcript(pcm, extract, infer):
    tokens = []
    for start, first, end in ranges(len(pcm)):
        logits = infer(extract(pcm[start:start+WINDOW]).reshape(INPUT_SHAPE))
        tokens.extend(logits.reshape(ROWS, CLASSES).argmax(axis=1)[first:end])
    return decode(tokens, labels())

stats = {}
for name in CLIPS:
    pcm = read_pcm(SOURCE/f"{name}.wav")
    stats[name] = {
        "full_model_alif_frontend_cpu": transcript(pcm, lambda pcm: frontend(pcm, full_scale, full_zero), full),
        "tiny_model_centered_global_db_cpu": transcript(pcm, lambda pcm: training_features(pcm, True), tiny),
        "tiny_model_centered_per_frame_db_cpu": transcript(pcm, lambda pcm: training_features(pcm, False), tiny),
    }
    print(name, stats[name], flush=True)
write_json(OUT/"host/diagnosis.json", stats)
