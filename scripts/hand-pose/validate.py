"""Prepare a fixed input, run the original LiteRT graph, and compare the FVP dump."""
import argparse
import json
from pathlib import Path

import numpy as np
from ai_edge_litert.interpreter import Interpreter, OpResolverType
from PIL import Image, ImageDraw, ImageOps


EDGE = 224
CANDIDATES = 1029
CHANNELS = (4, 1, 42, 21)
SCORE_THRESHOLD = 0.25


def prepare(model, image, out):
    fixture = ImageOps.exif_transpose(Image.open(image)).convert("RGB")
    width, height = fixture.size
    edge = min(width, height)
    x, y = (width - edge) // 2, (height - edge) // 2
    fixture = fixture.crop((x, y, x + edge, y + edge)).resize(
        (EDGE, EDGE), Image.Resampling.BILINEAR
    )
    fixture.save(out / "input.png")
    rgb = fixture.tobytes()
    with (out / "hand_pose_fixture.inc").open("w") as stream:
        for offset in range(0, len(rgb), 24):
            stream.write(", ".join(map(str, rgb[offset:offset + 24])) + ",\n")
    pixels = np.asarray(fixture, dtype=np.float32).transpose(2, 0, 1)[None] / 255
    pixels.astype("<f4").tofile(out / "input-f32.bin")

    runtime = Interpreter(
        model_path=str(model), experimental_op_resolver_type=OpResolverType.BUILTIN_REF
    )
    runtime.allocate_tensors()
    (tensor,) = runtime.get_input_details()
    if tuple(tensor["shape"]) != pixels.shape or tensor["dtype"] != np.float32:
        raise ValueError("Expected FLOAT32 NCHW input [1,3,224,224]")
    outputs = runtime.get_output_details()
    if len(outputs) != len(CHANNELS):
        raise ValueError("Expected four outputs")
    runtime.set_tensor(tensor["index"], pixels)
    runtime.invoke()
    arrays = []
    for channels, detail in zip(CHANNELS, outputs):
        if tuple(detail["shape"]) != (1, channels, CANDIDATES) or detail["dtype"] != np.float32:
            raise ValueError(f"Unexpected output tensor {detail['name']}")
        arrays.append(runtime.get_tensor(detail["index"]).ravel())
    np.concatenate(arrays).astype("<f4").tofile(out / "reference.bin")


def decode(data):
    boxes, scores, coords, confidence = [
        part.reshape(count, CANDIDATES)
        for count, part in zip(CHANNELS, np.split(data, np.cumsum(CHANNELS[:-1]) * CANDIDATES))
    ]
    best = int(np.argmax(scores[0]))
    if scores[0, best] < SCORE_THRESHOLD:
        raise ValueError(f"No hand on the fixture, highest score {scores[0, best]}")
    return {
        "candidate": best,
        "score": float(scores[0, best]),
        "box_cxcywh": boxes[:, best].tolist(),
        "points": np.column_stack((coords[:, best].reshape(-1, 2), confidence[:, best])).tolist(),
    }


def draw(out, result):
    canvas = Image.open(out / "input.png").convert("RGB")
    draw = ImageDraw.Draw(canvas)
    x, y, w, h = result["box_cxcywh"]
    draw.rectangle((x - w / 2, y - h / 2, x + w / 2, y + h / 2), outline="lime", width=2)
    points = result["points"]
    for start in (1, 5, 9, 13, 17):
        chain = (0, *range(start, start + 4))
        for first, second in zip(chain, chain[1:]):
            a, b = points[first], points[second]
            if a[2] >= SCORE_THRESHOLD and b[2] >= SCORE_THRESHOLD:
                draw.line((*a[:2], *b[:2]), fill="cyan", width=2)
    for x, y, score in points:
        if score >= SCORE_THRESHOLD:
            draw.ellipse((x - 2, y - 2, x + 2, y + 2), fill="yellow")
    canvas.resize((448, 448), Image.Resampling.NEAREST).save(out / "fvp-pose.png")


def compare(out):
    reference_data = np.fromfile(out / "reference.bin", dtype="<f4")
    result_data = np.fromfile(out / "fvp/output.bin", dtype="<f4")
    for array in (reference_data, result_data):
        if array.size != sum(CHANNELS) * CANDIDATES or not np.isfinite(array).all():
            raise ValueError("Output size or dtype is invalid")
    reference, result = decode(reference_data), decode(result_data)
    point_error = np.linalg.norm(
        np.array(reference["points"])[:, :2] - np.array(result["points"])[:, :2], axis=1
    )
    summary = {
        "reference": reference,
        "corstone_300": result,
        "raw_outputs_identical": reference_data.tobytes() == result_data.tobytes(),
        "max_raw_output_error": float(np.max(np.abs(reference_data - result_data))),
        "max_box_error_pixels": float(np.max(np.abs(
            np.array(reference["box_cxcywh"]) - np.array(result["box_cxcywh"])
        ))),
        "max_point_error_pixels": float(point_error.max()),
        "score_error": abs(reference["score"] - result["score"]),
    }
    draw(out, result)
    (out / "comparison.json").write_text(json.dumps(summary, indent=2) + "\n")
    print({key: value for key, value in summary.items() if key not in ("reference", "corstone_300")})
    if (summary["max_box_error_pixels"] > 6 or summary["max_point_error_pixels"] > 6
            or summary["score_error"] > 0.10):
        raise SystemExit("FVP differs from the CPU reference beyond the smoke-test tolerance")


if __name__ == "__main__":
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
