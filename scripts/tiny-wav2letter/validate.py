"""Verify the deployment model, reference tensors, and microphone frontend."""
import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import re
import subprocess
import wave
from pathlib import Path

import numpy as np

from deployment import ARENA_BYTES, BOOT_OFFSET, FLASH_BYTES, FULL_MODEL, HERE, MODEL, OUT, ROOT, SOURCE, VELA
RATE, FRAME, STRIDE, FRAMES = 16000, 512, 160, 296
MFCC, MELS, INPUT_CONTEXT = 13, 128, 98
ROWS, CLASSES, BLANK = 148, 29, 28
WINDOW = (FRAMES - 1) * STRIDE + FRAME
HOP = (FRAMES - 2 * INPUT_CONTEXT) * STRIDE
CONTEXT = INPUT_CONTEXT // 2
INPUT_SHAPE, OUTPUT_SHAPE = (1, FRAMES, MFCC * 3), (1, 1, ROWS, CLASSES)
CLIPS = ("testing_routine", "i_tell_you")
DELTA = np.array([.0666666667, .05, .0333333333, .0166666667,
                  -3.46944695e-18, -.0166666667, -.0333333333, -.05, -.0666666667],
                 dtype=np.float32)[::-1]
DELTA2 = np.array([.06060606, .01515152, -.01731602, -.03679654, -.04329004,
                   -.03679654, -.01731602, .01515152, .06060606], dtype=np.float32)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def write_json(path, report):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n")


def read_pcm(path):
    with wave.open(str(path), "rb") as clip:
        require((clip.getframerate(), clip.getnchannels(), clip.getsampwidth()) ==
                (RATE, 1, 2), f"{path} requires mono 16 kHz PCM16")
        return np.frombuffer(clip.readframes(clip.getnframes()), dtype="<i2")


def labels():
    alphabet = (SOURCE / "labels_wav2letter.txt").read_text().splitlines()
    require(len(alphabet) == CLASSES and alphabet[BLANK] == "$" and
            all(len(label) == 1 for label in alphabet), "Invalid CTC labels")
    return alphabet


def tables():
    f = np.float32
    freq = np.arange(FRAME // 2, dtype=f) * f(RATE / FRAME)
    freq_step = f(200 / 3)
    log_step = f(1.8562979903656 / 27)
    min_mel = f(1000) / freq_step

    def mel(freq):
        return np.where(freq >= 1000, min_mel + np.log(np.maximum(freq, 1000) / f(1000)) /
                        log_step, freq / freq_step)

    def hz(mel):
        return np.where(mel >= min_mel, f(1000) * np.exp(log_step * (mel - min_mel)),
                        mel * freq_step)

    centers = np.arange(MELS + 2, dtype=f) * (mel(f(8000)) / f(MELS + 1))
    left, center, right = (column[:, None] for column in (centers[:-2], centers[1:-1], centers[2:]))
    bins = mel(freq)
    weight = np.maximum(0, np.minimum((bins - left) / (center - left),
                                      (right - bins) / (right - center)))
    weight *= f(2) / (hz(right) - hz(left))
    window = f(.5) - f(.5) * np.cos(np.arange(FRAME, dtype=f) * f(2 * np.pi / FRAME))
    angles = np.zeros(MFCC, dtype=f)
    for k in range(1, MFCC):
        angles[k] = angles[k - 1] + f(np.pi / MELS)
    dct = np.cos(angles[:, None] * (np.arange(MELS, dtype=f) + f(.5)))
    dct[0] *= f(1 / np.sqrt(MELS))
    dct[1:] *= f(np.sqrt(2 / MELS))
    return window, weight, dct


def frontend(pcm, scale, zero):
    require(len(pcm) <= WINDOW and scale > 0, "Invalid frontend window or quantization")
    window, weights, dct = tables()
    frames = np.zeros((FRAMES, FRAME), np.float32)
    if len(pcm) >= FRAME:
        complete = np.lib.stride_tricks.sliding_window_view(pcm, FRAME)[::STRIDE]
        frames[:len(complete)] = complete.astype(np.float32) * (window / np.float32(32768))
    spectrum = np.fft.rfft(frames).astype(np.complex64)[:, :-1]
    power = spectrum.real ** 2 + spectrum.imag ** 2
    energy = power @ weights.T + np.float32(1e-10)
    decibels = np.log(energy) * np.float32(4.342944819032518)
    decibels = np.maximum(decibels, decibels.max(axis=1, keepdims=True) - np.float32(80))
    mfcc = decibels @ dct.T
    features = [mfcc]
    for kernel in (DELTA, DELTA2):
        values = np.zeros_like(mfcc)
        for tap in range(9):
            values[4:-4] += mfcc[tap:tap + FRAMES - 8] * kernel[tap]
        features.append(values)
    normalized = []
    for block in features:
        mean, std = block.mean(), block.std(ddof=1)
        normalized.append(block / std - mean / std if std else np.zeros_like(block))
    quant = np.concatenate(normalized, axis=1) / np.float32(scale) + np.float32(zero)
    return np.clip(np.copysign(np.floor(np.abs(quant) + .5), quant), -128, 127).astype(np.int8)


def ranges(samples):
    last = max(0, (samples - WINDOW + HOP - 1) // HOP)
    for index in range(last + 1):
        yield index * HOP, 0 if index == 0 else CONTEXT, ROWS if index == last else ROWS - CONTEXT


def decode(tokens, alphabet, previous=BLANK):
    text = []
    for token in tokens:
        if token != previous and token != BLANK:
            text.append(alphabet[token])
        previous = token
    return "".join(text)


def distance(a, b):
    costs = list(range(len(b) + 1))
    for row, left in enumerate(a, 1):
        previous, costs[0] = costs[0], row
        for col, right in enumerate(b, 1):
            previous, costs[col] = costs[col], min(costs[col] + 1, costs[col - 1] + 1,
                                                  previous + (left != right))
    return costs[-1]


def difference(a, b):
    require(a.shape == b.shape and a.dtype == b.dtype == np.int8, "Unexpected int8 tensor dimensions")
    delta = np.abs(a.astype(np.int16) - b)
    return {"max_abs_int8_diff": int(delta.max()), "mean_abs_int8_diff": float(delta.mean()),
            "different_values": int(np.count_nonzero(delta)), "values": int(delta.size),
            "raw_outputs_identical": not bool(delta.any())}


def fvp(features, name):
    directory = OUT / "fvp" / name
    directory.mkdir(parents=True, exist_ok=True)
    input_bin = directory / "input.bin"
    features.tofile(input_bin)
    subprocess.run([HERE / "run-fvp.sh", input_bin, directory], check=True)
    uart = (directory / "uart.log").read_text()
    active = int(re.search(r"NPU ACTIVE cycles: (\d+)", uart)[1])
    output = np.fromfile(directory / "output.bin", np.int8).reshape(OUTPUT_SHAPE)
    return output, active


def inspect():
    from tensorflow.lite.python import schema_py_generated as schema

    log = (OUT / "vela/compile.log").read_text()
    cpu, npu = (int(re.search(rf"^{name} operators = (\d+)", log, re.M)[1])
                for name in ("CPU", "NPU"))
    sram, flash = (float(re.search(rf"^Total {name} used\s+([\d.]+) KiB", log, re.M)[1])
                   for name in ("SRAM", "Off-chip Flash"))
    binary = VELA.read_bytes()
    model = schema.Model.GetRootAsModel(binary, 0)
    graph = model.Subgraphs(0)
    require(model.SubgraphsLength() == 1 and graph.OperatorsLength() == 1 and
            model.OperatorCodes(graph.Operators(0).OpcodeIndex()).CustomCode() == b"ethos-u",
            "Expected a single Ethos-U custom operator")
    if not FULL_MODEL:
        require(npu > 0 and sram <= 400 and 2.25 <= flash / 1024 <= 2.31,
                "Tiny Wav2Letter Vela budget failed")
    require(cpu == 0 and BOOT_OFFSET + len(binary) < FLASH_BYTES, "Vela deployment budget failed")

    def tensor(index, shape):
        t = graph.Tensors(index)
        require(tuple(t.ShapeAsNumpy()) == shape and t.Type() == schema.TensorType.INT8,
                "Vela tensor contract changed")
        quant = t.Quantization()
        require(quant.ScaleLength() == quant.ZeroPointLength() == 1, "Expected per-tensor quantization")
        return {"scale": float(quant.Scale(0)), "zero_point": int(quant.ZeroPoint(0))}

    report = {
        "vela_version": subprocess.check_output([ROOT / ".himax-deps/venv-vela/bin/vela",
                                                 "--version"], text=True).strip(),
        "cpu_operators": cpu, "npu_operators": npu, "npu_offload_percent": 100,
        "sram_kib": sram, "off_chip_flash_kib": flash, "model_bytes": len(binary),
        "flash_offset": hex(BOOT_OFFSET), "flash_end_exclusive": hex(BOOT_OFFSET + len(binary)),
        "model_sha256": hashlib.sha256(binary).hexdigest(),
        "input": tensor(graph.Inputs(0), INPUT_SHAPE),
        "output": tensor(graph.Outputs(0), OUTPUT_SHAPE),
    }
    require(report["vela_version"] == "5.2.0", "Expected Vela 5.2.0")
    if FULL_MODEL:
        with (OUT / "vela" / f"{MODEL}_summary_My_Sys_Cfg.csv").open() as stream:
            summary = next(csv.DictReader(stream))
        report.update(
            passes_before_fusing=int(summary["passes_before_fusing"]),
            passes_after_fusing=int(summary["passes_after_fusing"]),
            flash_headroom_bytes=FLASH_BYTES - BOOT_OFFSET - len(binary),
            expected_npu_operators=39,
            passed=npu == 39 and sram <= 760 and len(binary) == 13798960,
        )
    write_json(OUT / "vela/gate.json", report)
    return report


def parity():
    features = np.load(SOURCE / "ifm0.npy", allow_pickle=False)
    expected = np.load(SOURCE / "ofm0.npy", allow_pickle=False)
    require(features.shape == INPUT_SHAPE and features.dtype == np.int8, "Invalid reference input")
    actual, active = fvp(features, "reference")
    report = {**difference(actual, expected), "npu_active_cycles": active,
              "input_shape": INPUT_SHAPE, "output_shape": OUTPUT_SHAPE}
    if FULL_MODEL:
        uart = (OUT / "fvp/reference/uart.log").read_text()
        used = int(re.search(r"tensor arena\) size used: (\d+)", uart)[1])
        report["mlek_arena_used_bytes"] = used
        require(0 < used <= ARENA_BYTES, "MLEK runtime arena use exceeds WE2 reservation")
    write_json(OUT / "fvp/parity.json", report)
    print(json.dumps(report), flush=True)
    require(report["raw_outputs_identical"] and active > 0, "Reference FVP parity gate failed")


def clip_windows(name, scale, zero):
    pcm = read_pcm(SOURCE / f"{name}.wav")
    for start, first, end in ranges(len(pcm)):
        samples = pcm[start:start + WINDOW]
        yield start, first, end, samples, frontend(samples, scale, zero).reshape(INPUT_SHAPE)


def compare_clip(name, scale, zero, infer, host, runs=None):
    pcm = read_pcm(SOURCE / f"{name}.wav")
    ground_truth = re.search(rf'- {name}\.wav[^\n]*\n  - "([^"]+)"',
                             (SOURCE / "files.md").read_text())[1]
    alphabet = labels()
    tokens = {"fvp": [], "cpu": [], "cpp_fvp": []}
    windows = []
    windows_in = clip_windows(name, scale, zero) if runs is None else (window for window, _ in runs)
    for i, (start, first, end, samples, features) in enumerate(windows_in):
        fvp_logits, active = fvp(features, f"{name}-{i}") if runs is None else runs[i][1].result()
        cpu_logits = infer(features)
        for key, logits in (("fvp", fvp_logits), ("cpu", cpu_logits)):
            tokens[key].extend(logits.reshape(ROWS, CLASSES).argmax(axis=1)[first:end])
        report = {"start_sample": start, "available_samples": len(samples),
                  "output_rows": [first, end], "npu_active_cycles": active,
                  "first_window_fvp": decode(fvp_logits.reshape(ROWS, CLASSES).argmax(axis=1), alphabet),
                  "fvp_vs_cpu": difference(fvp_logits, cpu_logits)}
        if host:
            folder = OUT / "fvp" / f"{name}-{i}-cpp"
            folder.mkdir(parents=True, exist_ok=True)
            samples.astype("<i2", copy=False).tofile(folder / "pcm.bin")
            cpp_input = folder / "ifm.bin"
            subprocess.run([host, "frontend", folder / "pcm.bin", str(scale), str(zero), cpp_input],
                           check=True)
            cpp_features = np.fromfile(cpp_input, np.int8).reshape(INPUT_SHAPE)
            if FULL_MODEL and np.array_equal(cpp_features, features):
                # The same IFM bytes exercise the same NPU command stream.
                cpp_logits, cpp_active = fvp_logits, active
                cpp_logits.tofile(folder / "output.bin")
                report["cpp_reused_identical_ifm_inference"] = True
            else:
                cpp_logits, cpp_active = fvp(cpp_features, f"{name}-{i}-cpp")
            cpp_text = subprocess.check_output([host, "decode", folder / "output.bin"], text=True)
            python_text = decode(cpp_logits.reshape(ROWS, CLASSES).argmax(axis=1), alphabet)
            require(cpp_text == python_text, "C++ per-window CTC mismatch")
            tokens["cpp_fvp"].extend(cpp_logits.reshape(ROWS, CLASSES).argmax(axis=1)[first:end])
            report.update(cpp_vs_python_ifm=difference(cpp_features, features),
                          cpp_fvp_vs_python_fvp=difference(cpp_logits, fvp_logits),
                          cpp_fvp_active_cycles=cpp_active, cpp_full_window_decode=cpp_text)
        windows.append(report)
    result = {"samples": len(pcm), "seconds": len(pcm) / RATE,
              "ground_truth": ground_truth, "windows": windows}
    for key, values in tokens.items():
        if key == "cpp_fvp" and not host:
            continue
        text = decode(values, alphabet)
        expected, actual = ground_truth.lower(), " ".join(text.lower().split())
        cer = distance(expected, actual) / len(expected)
        result[key] = {"text": text, "character_error_rate": cer,
                       "character_similarity": 1 - distance(expected, actual) / max(len(expected), len(actual)),
                       "word_error_rate": distance(expected.split(), actual.split()) / len(expected.split())}
    if host:
        cpp_output = subprocess.check_output([host, "stitch", *[
            str(OUT / "fvp" / f"{name}-{i}-cpp" / "output.bin") for i in range(len(windows))
        ]], text=True)
        result["cpp_stitched_decoder"] = cpp_output
        require(cpp_output == result["cpp_fvp"]["text"], "C++ stitched CTC mismatch")
    return result


def cpu_runner(meta, path=SOURCE / f"{MODEL}.tflite", verify_quantization=True):
    import tensorflow as tf

    scale, zero = meta["input"]["scale"], meta["input"]["zero_point"]
    interpreter = tf.lite.Interpreter(model_path=str(path), num_threads=1,
                                      experimental_op_resolver_type=tf.lite.experimental.OpResolverType.BUILTIN_REF)
    interpreter.allocate_tensors()
    input_tensor, output_tensor = interpreter.get_input_details()[0], interpreter.get_output_details()[0]
    if verify_quantization:
        require(tuple(input_tensor["quantization"]) == (scale, zero), "CPU/Vela input quantization differs")
        require(tuple(output_tensor["quantization"]) ==
            (meta["output"]["scale"], meta["output"]["zero_point"]), "CPU/Vela output quantization differs")

    def infer(features):
        interpreter.set_tensor(input_tensor["index"], features)
        interpreter.invoke()
        return interpreter.get_tensor(output_tensor["index"])

    return infer, input_tensor["quantization"]


def audio(host):
    meta = inspect()
    scale, zero = meta["input"]["scale"], meta["input"]["zero_point"]
    infer, _ = cpu_runner(meta)
    if FULL_MODEL:
        with ThreadPoolExecutor(max_workers=4) as pool:
            runs = {
                name: [
                    (window, pool.submit(fvp, window[-1], f"{name}-{i}"))
                    for i, window in enumerate(clip_windows(name, scale, zero))
                ]
                for name in CLIPS
            }
            reports = {name: compare_clip(name, scale, zero, infer, host if name == CLIPS[0] else None, runs[name])
                       for name in CLIPS}
    else:
        reports = {name: compare_clip(name, scale, zero, infer, host if name == CLIPS[0] else None)
                   for name in CLIPS}
    write_json(OUT / "fvp/audio.json", reports)
    for name, report in reports.items():
        print(f'{name} FVP {report["fvp"]}', flush=True)
        print(f'{name} CPU {report["cpu"]}', flush=True)
    report = reports[CLIPS[0]]
    require(all(w["fvp_vs_cpu"]["raw_outputs_identical"] and w["npu_active_cycles"] > 0
                for clip in reports.values() for w in clip["windows"]),
            "Vela FVP and CPU reference audio logits differ")
    require(report["fvp"]["text"] == report["cpp_fvp"]["text"] == report["cpu"]["text"],
            "Testing routine transcript mismatch")
    if FULL_MODEL:
        require(len(report["windows"]) == 2 and
                all(w["cpp_vs_python_ifm"]["raw_outputs_identical"] and
                    w["cpp_fvp_vs_python_fvp"]["raw_outputs_identical"] for w in report["windows"]),
                "C++ frontend or resulting logits differ for testing_routine")
        require(all(clip["fvp"]["character_similarity"] >= .85 for clip in reports.values()),
                "Full Wav2Letter transcript similarity below 85%")
    else:
        require(all(w["cpp_vs_python_ifm"]["max_abs_int8_diff"] <= 1 and
                    w["cpp_vs_python_ifm"]["mean_abs_int8_diff"] <= .03 for w in report["windows"]),
                "C++ frontend exceeds 1 LSB max / 0.03 LSB mean tolerance")


def alif_parity(reference):
    meta = json.loads((OUT / "vela/gate.json").read_text())
    scale, zero = meta["input"]["scale"], meta["input"]["zero_point"]
    first = OUT / "fvp/testing_routine-0"
    directory = OUT / "host"
    pcm_path, ref_path = directory / "alif-testing-routine.pcm", directory / "alif-testing-routine-ifm.bin"
    read_pcm(SOURCE / "testing_routine.wav")[:WINDOW].tofile(pcm_path)
    subprocess.run([reference, pcm_path, str(scale), str(zero), ref_path], check=True)
    actual = np.fromfile(first / "input.bin", np.int8).reshape(INPUT_SHAPE)
    alif = np.fromfile(ref_path, np.int8).reshape(INPUT_SHAPE)
    fvp_logits = np.fromfile(first / "output.bin", np.int8).reshape(OUTPUT_SHAPE)
    infer, _ = cpu_runner(meta)
    alif_logits = infer(alif)
    alphabet = labels()
    def text(logits):
        return decode(logits.reshape(ROWS, CLASSES).argmax(axis=1), alphabet)

    report = {"fixture": "testing_routine.wav", "window_samples": WINDOW,
              "alif_host_vs_python_ifm": difference(alif, actual),
              "alif_ifm_cpu_vs_python_ifm_fvp": difference(alif_logits, fvp_logits),
              "alif_ifm_cpu_decode": text(alif_logits), "python_ifm_fvp_decode": text(fvp_logits)}
    report["decoded_strings_identical"] = report["alif_ifm_cpu_decode"] == report["python_ifm_fvp_decode"]
    write_json(directory / "alif-parity.json", report)
    print(json.dumps(report, indent=2), flush=True)
    stats = report["alif_host_vs_python_ifm"]
    require(stats["max_abs_int8_diff"] <= 1 and stats["mean_abs_int8_diff"] <= .03,
            "Unmodified Alif host preprocessing exceeds tolerance")
    require(report["decoded_strings_identical"],
            "Unmodified Alif host frontend gives a different decoded string")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("inspect", "parity", "audio", "alif"))
    parser.add_argument("--host", type=Path)
    args = parser.parse_args()
    if args.phase == "inspect":
        report = inspect()
        print(json.dumps(report, indent=2))
        require(report.get("passed", True), "Full Wav2Letter Vela contract failed")
    elif args.phase == "parity":
        parity()
    else:
        if not args.host:
            parser.error("--host is required for C++ parity")
        (alif_parity if args.phase == "alif" else audio)(args.host.resolve())
