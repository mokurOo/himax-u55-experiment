#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Arm Limited and/or its affiliates <open-source-office@arm.com>
# SPDX-License-Identifier: Apache-2.0
"""Prepare one 192x160 grayscale fixture and compare Corstone-300 raw INT8 outputs."""
import argparse
import json
import math
from pathlib import Path

import numpy as np
from ai_edge_litert.interpreter import Interpreter, OpResolverType
from PIL import Image, ImageDraw


INPUT_WIDTH = 192
INPUT_HEIGHT = 160
INPUT_SIZE = (INPUT_WIDTH, INPUT_HEIGHT)  # (W, H) for PIL
HEAD_SHAPES = ((20, 24, 41), (10, 12, 41), (5, 6, 41))
OUTPUT_SIZES = tuple(int(np.prod(shape)) for shape in HEAD_SHAPES) + (630,)
OUTPUT_BYTES = sum(OUTPUT_SIZES)  # INT8 outputs: 1 byte per element
SCORE_THRESHOLD = 0.25
NMS_THRESHOLD = 0.45
MAX_DETECTIONS = 20
LABELS = (
    "BARCODE", "DM", "HANXIN", "QR", "PDF", "AZTEC", "MAXI", "DOT", "GM",
)


def sigmoid(value):
    value = np.asarray(value, dtype=np.float32)
    return 1.0 / (1.0 + np.exp(-value))


def read_gray(path):
    image = Image.open(path).convert("L")
    if image.size != INPUT_SIZE:
        image = image.resize(INPUT_SIZE, Image.Resampling.BILINEAR)
    return image


def rotated_iou(first, second):
    def covariance(box):
        width_variance = box["w"] ** 2 / 12.0
        height_variance = box["h"] ** 2 / 12.0
        cosine, sine = math.cos(box["angle"]), math.sin(box["angle"])
        return (width_variance * cosine ** 2 + height_variance * sine ** 2,
                width_variance * sine ** 2 + height_variance * cosine ** 2,
                (width_variance - height_variance) * cosine * sine)

    a1, b1, c1 = covariance(first)
    a2, b2, c2 = covariance(second)
    a, b, c = a1 + a2, b1 + b2, c1 + c2
    dx, dy = first["cx"] - second["cx"], first["cy"] - second["cy"]
    eps = 1e-7
    determinant = a * b - c * c
    first_det = max(0.0, a1 * b1 - c1 * c1)
    second_det = max(0.0, a2 * b2 - c2 * c2)
    translation = (0.25 * (a * dy * dy + b * dx * dx) - 0.5 * c * dx * dy) / (determinant + eps)
    shape = 0.5 * math.log(determinant / (4.0 * math.sqrt(first_det * second_det) + eps) + eps)
    distance = min(100.0, max(eps, translation + shape))
    return min(1.0, max(0.0, 1.0 - math.sqrt(1.0 - math.exp(-distance) + eps)))


def dequantize_outputs(raw_int8, quant_params):
    outputs = []
    offset = 0
    for count, qp in zip(OUTPUT_SIZES, quant_params):
        chunk = raw_int8[offset:offset + count].astype(np.float32)
        outputs.append((chunk - float(qp["zero_point"])) * float(qp["scale"]))
        offset += count
    return outputs


def decode(dequant_arrays):
    outputs = [arr.reshape(shape) for arr, shape in zip(dequant_arrays[:3], HEAD_SHAPES)]
    angles = dequant_arrays[3].reshape(1, 1, 630).ravel()
    detections = []
    angle_offset = 0
    for head, stride in zip(outputs, (8, 16, 32)):
        height, width, channels = head.shape
        feature_cells = height * width
        if channels != 41:
            raise ValueError(f"Invalid DFL/class head channels: {head.shape}")
        for y in range(height):
            for x in range(width):
                values = head[y, x]
                class_id = int(np.argmax(values[32:41]))
                score = float(sigmoid(values[32 + class_id]))
                if score < SCORE_THRESHOLD:
                    continue
                bins = np.arange(8, dtype=np.float32)
                distances = []
                for side in range(4):
                    logits = values[side * 8:(side + 1) * 8]
                    probability = np.exp(logits - np.max(logits))
                    distances.append(float(np.dot(probability / probability.sum(), bins)))
                angle = (float(sigmoid(angles[angle_offset + y * width + x])) - 0.25) * math.pi
                left, top, right, bottom = distances
                cosine, sine = math.cos(angle), math.sin(angle)
                cx = (x + 0.5 + ((right - left) * cosine - (bottom - top) * sine) / 2) * stride
                cy = (y + 0.5 + ((right - left) * sine + (bottom - top) * cosine) / 2) * stride
                box_width, box_height = (left + right) * stride, (top + bottom) * stride
                extent_x = (abs(cosine) * box_width + abs(sine) * box_height) / 2
                extent_y = (abs(sine) * box_width + abs(cosine) * box_height) / 2
                if (cx + extent_x <= 0 or cy + extent_y <= 0
                        or cx - extent_x >= INPUT_WIDTH or cy - extent_y >= INPUT_HEIGHT):
                    continue
                detections.append({"class_id": class_id, "score": score, "cx": cx, "cy": cy,
                                   "w": box_width, "h": box_height, "angle": angle})
        angle_offset += feature_cells
    detections.sort(key=lambda item: item["score"], reverse=True)
    selected = []
    for candidate in detections:
        if any(candidate["class_id"] == previous["class_id"]
               and rotated_iou(candidate, previous) > NMS_THRESHOLD for previous in selected):
            continue
        selected.append(candidate)
        if len(selected) >= MAX_DETECTIONS:
            break
    return selected


def draw_result(out, detections):
    image = Image.open(out / "input.png").convert("RGB")
    draw = ImageDraw.Draw(image)
    for index, result in enumerate(detections):
        cosine, sine = math.cos(result["angle"]), math.sin(result["angle"])
        corners = []
        for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            px, py = x * result["w"] / 2, y * result["h"] / 2
            corners.append((result["cx"] + px * cosine - py * sine,
                            result["cy"] + px * sine + py * cosine))
        color = (0, 255, 64) if index == 0 else (255, 190, 0)
        draw.line(corners + [corners[0]], fill=color, width=2, joint="curve")
        label = f"{LABELS[result['class_id']]} {result['score']:.2f}"
        draw.text(corners[0], label, fill=color, stroke_width=1, stroke_fill=(0, 0, 0))
    image.resize((INPUT_WIDTH * 2, INPUT_HEIGHT * 2), Image.Resampling.NEAREST).save(
        out / "qrcode-pruned-fvp.png"
    )


def prepare(model, image_path, out):
    out.mkdir(parents=True, exist_ok=True)
    image = read_gray(image_path)
    pixels = np.asarray(image, dtype=np.uint8)
    quantized = (pixels.astype(np.int16) - 128).astype(np.int8)[None, :, :, None]
    quantized.tofile(out / "input-int8.bin")
    with (out / "qrcode_pruned_fixture.inc").open("w") as stream:
        flat = pixels.ravel()
        for offset in range(0, flat.size, 24):
            stream.write(", ".join(map(str, flat[offset:offset + 24])) + ",\n")
    image.save(out / "input.png")

    runtime = Interpreter(
        model_path=str(model), experimental_op_resolver_type=OpResolverType.BUILTIN_REF
    )
    runtime.allocate_tensors()
    (input_detail,) = runtime.get_input_details()
    scale, zero = input_detail["quantization"]
    if (tuple(input_detail["shape"]) != (1, INPUT_HEIGHT, INPUT_WIDTH, 1)
            or input_detail["dtype"] != np.int8
            or abs(scale - 1 / 255) > 1e-6 or zero != -128):
        raise ValueError(f"Unexpected grayscale input contract: {input_detail}")
    outputs = runtime.get_output_details()
    expected_shapes = tuple((1, *shape) for shape in HEAD_SHAPES) + ((1, 1, 630),)
    if len(outputs) != 4:
        raise ValueError(f"Expected four output tensors, got {len(outputs)}")
    runtime.set_tensor(input_detail["index"], quantized)
    runtime.invoke()
    arrays = []
    quant_params = []
    for detail, shape in zip(outputs, expected_shapes):
        if tuple(detail["shape"]) != shape or detail["dtype"] != np.int8:
            raise ValueError(f"Unexpected output contract for {detail['name']}: {detail}")
        value = runtime.get_tensor(detail["index"])
        arrays.append(value.astype(np.int8, copy=False).ravel())
        out_scale, out_zp = detail["quantization"]
        quant_params.append({
            "name": detail["name"],
            "shape": list(shape),
            "scale": float(out_scale),
            "zero_point": int(out_zp),
        })
    raw_ref = np.concatenate(arrays)
    raw_ref.tofile(out / "reference.bin")
    ref_dets = decode(dequantize_outputs(raw_ref, quant_params))
    meta = {
        "input": str(image_path),
        "input_bytes": int(quantized.nbytes),
        "output_bytes": OUTPUT_BYTES,
        "fixture_size": list(image.size),
        "outputs": quant_params,
        "cpu_top_detection": ref_dets[0] if ref_dets else None,
    }
    (out / "reference_meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(json.dumps(meta, indent=2))


def compare(out):
    meta = json.loads((out / "reference_meta.json").read_text())
    quant_params = meta["outputs"]
    reference = np.fromfile(out / "reference.bin", dtype=np.int8)
    actual = np.fromfile(out / "fvp/output.bin", dtype=np.int8)
    expected_count = sum(OUTPUT_SIZES)
    if reference.size != expected_count or actual.size != expected_count:
        raise ValueError(f"Unexpected OFM size: reference={reference.size}, FVP={actual.size}, "
                         f"expected={expected_count}")
    ref_deq = dequantize_outputs(reference, quant_params)
    act_deq = dequantize_outputs(actual, quant_params)
    detections = decode(act_deq)
    draw_result(out, detections)
    output_summaries = []
    offset = 0
    for index, (count, r_f, a_f) in enumerate(zip(OUTPUT_SIZES, ref_deq, act_deq)):
        r_i = reference[offset:offset + count].astype(np.int32)
        a_i = actual[offset:offset + count].astype(np.int32)
        output_summaries.append({
            "index": index,
            "elements": count,
            "max_abs_int8_diff": int(np.max(np.abs(r_i - a_i))),
            "max_abs_error": float(np.max(np.abs(r_f - a_f))),
            "mean_abs_error": float(np.mean(np.abs(r_f - a_f))),
        })
        offset += count
    ref_cat = np.concatenate(ref_deq)
    act_cat = np.concatenate(act_deq)
    max_int8_diff = int(np.max(np.abs(reference.astype(np.int32) - actual.astype(np.int32))))
    report = {
        "raw_outputs_identical": reference.tobytes() == actual.tobytes(),
        "max_abs_int8_diff": max_int8_diff,
        "max_abs_error": float(np.max(np.abs(ref_cat - act_cat))),
        "mean_abs_error": float(np.mean(np.abs(ref_cat - act_cat))),
        "outputs": output_summaries,
        "detections_after_rotated_nms": [
            {"class_id": d["class_id"], "label": LABELS[d["class_id"]],
             "score": d["score"], "cx": d["cx"], "cy": d["cy"],
             "width": d["w"], "height": d["h"], "angle_degrees": math.degrees(d["angle"])}
            for d in detections
        ],
    }
    (out / "comparison.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    if max_int8_diff > 0:
        raise SystemExit(f"FVP INT8 outputs differ from CPU reference (max_abs_int8_diff={max_int8_diff})")
    if not detections:
        raise SystemExit("No detections found on FVP output")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    prepare_args = actions.add_parser("prepare")
    prepare_args.add_argument("model", type=Path)
    prepare_args.add_argument("image", type=Path)
    prepare_args.add_argument("out", type=Path)
    actions.add_parser("compare").add_argument("out", type=Path)
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.model, args.image, args.out)
    else:
        compare(args.out)


if __name__ == "__main__":
    main()
