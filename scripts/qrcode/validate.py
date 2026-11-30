#!/usr/bin/env python3
"""Prepare one grayscale QR fixture and compare Corstone-300 raw outputs."""
import argparse
import json
import math
from pathlib import Path

import numpy as np
from ai_edge_litert.interpreter import Interpreter, OpResolverType
from PIL import Image, ImageDraw


INPUT_SIZE = (256, 256)
HEAD_SHAPES = ((32, 32, 47), (16, 16, 47), (8, 8, 47))
OUTPUT_SIZES = tuple(int(np.prod(shape)) for shape in HEAD_SHAPES) + (1344,)
OUTPUT_BYTES = sum(OUTPUT_SIZES) * 4
SCORE_THRESHOLD = 0.25
NMS_THRESHOLD = 0.45
MAX_DETECTIONS = 20
LABELS = (
    "BARCODE", "DM", "HANXIN", "QR", "PDF", "AZTEC", "CODEONE", "DOT",
    "GM", "MAXI", "MPDF", "ULTRA", "UPN", "CLASS13", "CLASS14",
)


def sigmoid(value):
    value = np.asarray(value, dtype=np.float32)
    return 1.0 / (1.0 + np.exp(-value))


def read_gray(path):
    image = Image.open(path).convert("L")
    if image.size != INPUT_SIZE:
        image = image.resize(INPUT_SIZE, Image.Resampling.BILINEAR)
    return image


def prepare(model, image_path, out):
    out.mkdir(parents=True, exist_ok=True)
    image = read_gray(image_path)
    pixels = np.asarray(image, dtype=np.uint8)
    # Model quantization is scale=1/255, zero_point=-128. The MLEK QR
    # preprocessing lookup therefore maps an 8-bit gray pixel to pixel - 128.
    quantized = (pixels.astype(np.int16) - 128).astype(np.int8)[None, :, :, None]
    quantized.tofile(out / "input-int8.bin")
    with (out / "qrcode_fixture.inc").open("w") as stream:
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
    if (tuple(input_detail["shape"]) != (1, 256, 256, 1) or input_detail["dtype"] != np.int8
            or abs(scale - 1 / 255) > 1e-8 or zero != -128):
        raise ValueError(f"Unexpected grayscale input contract: {input_detail}")
    outputs = runtime.get_output_details()
    expected_shapes = tuple((1, *shape) for shape in HEAD_SHAPES) + ((1, 1, 1344),)
    if len(outputs) != 4:
        raise ValueError(f"Expected four output tensors, got {len(outputs)}")
    runtime.set_tensor(input_detail["index"], quantized)
    runtime.invoke()
    arrays = []
    for detail, shape in zip(outputs, expected_shapes):
        if tuple(detail["shape"]) != shape or detail["dtype"] != np.float32:
            raise ValueError(f"Unexpected output contract for {detail['name']}: {detail}")
        value = runtime.get_tensor(detail["index"])
        if not np.isfinite(value).all():
            raise ValueError(f"Non-finite values in {detail['name']}")
        arrays.append(value.astype("<f4", copy=False).ravel())
    np.concatenate(arrays).tofile(out / "reference.bin")
    print(json.dumps({"input": str(image_path), "input_bytes": quantized.nbytes,
                      "output_bytes": OUTPUT_BYTES, "fixture_size": list(image.size)}, indent=2))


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


def decode(raw):
    outputs = []
    offset = 0
    for shape, count in zip(HEAD_SHAPES, OUTPUT_SIZES):
        outputs.append(raw[offset:offset + count].reshape(shape))
        offset += count
    angles = raw[offset:].reshape(1, 1, 1344).ravel()
    detections = []
    angle_offset = 0
    for head, stride in zip(outputs, (8, 16, 32)):
        height, width, channels = head.shape
        feature_cells = height * width
        if channels != 47:
            raise ValueError(f"Invalid DFL/class head channels: {head.shape}")
        for y in range(height):
            for x in range(width):
                values = head[y, x]
                class_id = int(np.argmax(values[32:47]))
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
                        or cx - extent_x >= 256 or cy - extent_y >= 256):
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
    image.resize((512, 512), Image.Resampling.NEAREST).save(out / "qrcode-fvp.png")


def compare(out):
    reference = np.fromfile(out / "reference.bin", dtype="<f4")
    actual = np.fromfile(out / "fvp/output.bin", dtype="<f4")
    expected_count = sum(OUTPUT_SIZES)
    if reference.size != expected_count or actual.size != expected_count:
        raise ValueError(f"Unexpected OFM size: reference={reference.size}, FVP={actual.size}, "
                         f"expected={expected_count}")
    if not np.isfinite(reference).all() or not np.isfinite(actual).all():
        raise ValueError("Non-finite FVP or reference tensor values")
    detections = decode(actual)
    draw_result(out, detections)
    output_summaries = []
    offset = 0
    for index, count in enumerate(OUTPUT_SIZES):
        expected = reference[offset:offset + count]
        found = actual[offset:offset + count]
        output_summaries.append({"index": index, "elements": count,
                                 "max_abs_error": float(np.max(np.abs(expected - found))),
                                 "mean_abs_error": float(np.mean(np.abs(expected - found)))})
        offset += count
    report = {
        "raw_outputs_identical": reference.tobytes() == actual.tobytes(),
        "max_abs_error": float(np.max(np.abs(reference - actual))),
        "mean_abs_error": float(np.mean(np.abs(reference - actual))),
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
    if report["max_abs_error"] > 0.02:
        raise SystemExit("FVP outputs differ from the CPU reference by more than 0.02")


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
