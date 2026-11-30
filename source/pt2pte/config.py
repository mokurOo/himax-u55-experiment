"""Typed configuration loading for the PT-to-PTE pipeline."""

from __future__ import annotations

import argparse
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


def cache_bytes(value: str) -> int:
    match = re.fullmatch(r"(\d+)(b|k|kib|m|mib)?", value.lower())
    if not match:
        raise argparse.ArgumentTypeError("Use bytes or an integer with KiB/MiB, e.g. 131072 or 128KiB")
    units = {None: 1, "b": 1, "k": 1024, "kib": 1024, "m": 1024**2, "mib": 1024**2}
    return int(match[1]) * units[match[2]]


def resolve_vela_flags(
    target: dict[str, Any], *, cache_size: int | None = None,
    optimise: str | None = None, default_cache: int | None = None,
) -> tuple[tuple[str, ...], int | None, str]:
    """Resolve CLI > structured YAML > extra flags > defaults for both entry points."""
    flags = target.get("vela_extra_flags", [])
    if not isinstance(flags, list) or not all(isinstance(flag, str) for flag in flags):
        raise ValueError("target.vela_extra_flags must be a list of strings")
    remaining = []
    values = {}
    iterator = iter(flags)
    for flag in iterator:
        key, separator, value = flag.partition("=")
        if key not in {"--arena-cache-size", "--optimise"}:
            remaining.append(flag)
            continue
        if not separator:
            value = next(iterator, "")
        if not value or value.startswith("--"):
            raise ValueError(f"Missing value for {key}")
        values[key] = value
    raw_cache = cache_size
    if raw_cache is None:
        raw_cache = target.get("cache_size")
    if raw_cache is None:
        raw_cache = values.get("--arena-cache-size", default_cache)
    try:
        resolved_cache = None if raw_cache is None else cache_bytes(str(raw_cache))
    except argparse.ArgumentTypeError as error:
        raise ValueError(str(error)) from error
    resolved_optimise = optimise if optimise is not None else target.get("optimise")
    if resolved_optimise is None:
        resolved_optimise = values.get("--optimise", "Performance")
    if not isinstance(resolved_optimise, str) or resolved_optimise not in {"Performance", "Size"}:
        raise ValueError("target.optimise must be Performance or Size")
    remaining.append(f"--optimise={resolved_optimise}")
    if resolved_cache is not None:
        remaining.append(f"--arena-cache-size={resolved_cache}")
    return tuple(remaining), resolved_cache, resolved_optimise


@dataclass(frozen=True)
class ModelConfig:
    adapter: str
    weights: Path
    input_size: int | tuple[int, int] | None
    pose_output: str = "split"
    architecture: str | None = None
    num_classes: int | None = None


@dataclass(frozen=True)
class CalibrationConfig:
    provider: str
    ndjson: Path | None
    image_list: Path | None
    images_root: Path | None
    split: str
    count: int
    seed: int


@dataclass(frozen=True)
class TargetConfig:
    accelerator: str
    system_config: str
    memory_mode: str
    vela_ini: Path | None
    vela_extra_flags: tuple[str, ...]


@dataclass(frozen=True)
class OutputConfig:
    directory: Path
    name: str
    save_intermediates: bool


@dataclass(frozen=True)
class DiagnosticsConfig:
    debug: bool


@dataclass(frozen=True)
class ToolkitConfig:
    model: ModelConfig
    calibration: CalibrationConfig
    target: TargetConfig
    output: OutputConfig
    diagnostics: DiagnosticsConfig


def _path(base: Path, value: str | None) -> Path | None:
    if value is None:
        return None
    candidate = Path(value).expanduser()
    return (candidate if candidate.is_absolute() else base / candidate).resolve()


def _input_size(value: Any) -> int | tuple[int, int] | None:
    if value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return int(value[0]), int(value[1])
    raise ValueError("model.input_size must be null, an integer, or [height, width]")


def _pose_output(value: Any) -> str:
    result = str(value if value is not None else "split").lower()
    if result not in {"packed", "split"}:
        raise ValueError("model.pose_output must be 'packed' or 'split'")
    return result


def load_config(
    path: str | Path,
    *,
    weights: str | Path | None = None,
    accelerator: str | None = None,
) -> ToolkitConfig:
    config_path = Path(path).expanduser().resolve()
    if not config_path.is_file():
        raise FileNotFoundError(f"configuration file does not exist: {config_path}")
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    missing = [name for name in ("model", "calibration", "target", "output") if name not in raw]
    if missing:
        raise ValueError(f"configuration is missing sections: {', '.join(missing)}")

    base = config_path.parent
    model = raw["model"]
    calibration = raw["calibration"]
    target = raw["target"]
    output = raw["output"]
    diagnostics = raw.get("diagnostics", {})
    count = int(calibration.get("count", 200))
    if count <= 0:
        raise ValueError("calibration.count must be greater than zero")

    resolved_weights = _path(base, model["weights"])
    if weights is not None:
        override_weights = Path(weights).expanduser()
        resolved_weights = override_weights.resolve()
    if resolved_weights is None:
        raise ValueError("model.weights must be provided")

    return ToolkitConfig(
        model=ModelConfig(
            adapter=str(model["adapter"]),
            weights=resolved_weights,
            input_size=_input_size(model.get("input_size")),
            pose_output=_pose_output(model.get("pose_output")),
            architecture=model.get("architecture"),
            num_classes=(int(model["num_classes"]) if model.get("num_classes") is not None else None),
        ),
        calibration=CalibrationConfig(
            provider=str(calibration["provider"]),
            ndjson=_path(base, calibration.get("ndjson")),
            image_list=_path(base, calibration.get("image_list")),
            images_root=_path(base, calibration.get("images_root")),
            split=str(calibration.get("split", "train")),
            count=count,
            seed=int(calibration.get("seed", 42)),
        ),
        target=TargetConfig(
            accelerator=str(accelerator if accelerator is not None else target["accelerator"]),
            system_config=str(target["system_config"]),
            memory_mode=str(target.get("memory_mode", "Sram_Only")),
            vela_ini=_path(base, target.get("vela_ini")),
            vela_extra_flags=resolve_vela_flags(target)[0],
        ),
        output=OutputConfig(
            directory=_path(base, output["directory"]),  # type: ignore[arg-type]
            name=str(output["name"]),
            save_intermediates=bool(output.get("save_intermediates", True)),
        ),
        diagnostics=DiagnosticsConfig(debug=bool(diagnostics.get("debug", False))),
    )
