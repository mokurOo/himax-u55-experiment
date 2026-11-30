"""Compile an existing quantized PT2 ExportedProgram, without calibration."""
from __future__ import annotations

import argparse
import contextlib
import csv
from datetime import datetime
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import shutil
import sys
import traceback


def cache_bytes(value: str) -> int:
    # Lazy import keeps the standalone --help path independent of package setup.
    from pt2pte.config import cache_bytes as parse_cache_bytes

    return parse_cache_bytes(value)


def tag(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("._") or "model"


def build_name(name: str, target: str, mode: str, cache: int | None, system: str) -> str:
    size = "auto" if cache is None else (f"{cache // 1024}KiB" if cache % 1024 == 0 else f"{cache}B")
    label = tag(name.removesuffix("_pt2e"))[:32].rstrip("._-") or "model"
    hardware = tag(target.removeprefix("ethos-"))[:16]
    memory = {"Dedicated_Sram": "ded", "Shared_Sram": "shr", "Sram_Only": "sram"}.get(mode, tag(mode)[:8])
    fingerprint = hashlib.sha256(json.dumps([name, target, mode, cache, system]).encode()).hexdigest()[:8]
    return f"{label}_{hardware}_{memory}_{size}_{fingerprint}"


@contextlib.contextmanager
def capture_log(path: Path):
    """Capture Python, native compiler and subprocess diagnostics together."""
    sys.stdout.flush()
    sys.stderr.flush()
    saved = [os.dup(1), os.dup(2)]
    try:
        with path.open("w") as handle:
            os.dup2(handle.fileno(), 1)
            os.dup2(handle.fileno(), 2)
            yield
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
        for fd, original in zip((1, 2), saved):
            os.dup2(original, fd)
            os.close(original)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, nargs="?", help="Quantized .pt2 saved by export_pte.sh")
    parser.add_argument("--config", type=Path, help="YAML configuration; explicit CLI options take precedence")
    parser.add_argument("--target", "--accelerator")
    parser.add_argument("--vela-ini", type=Path)
    parser.add_argument("--system-config")
    parser.add_argument("--memory-mode")
    parser.add_argument("--cache-size", type=cache_bytes)
    parser.add_argument("--optimise", choices=("Performance", "Size"))
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--name", help="Model label; defaults to input filename stem")
    args = parser.parse_args(argv)
    defaults = dict(target="ethos-u85-1024", memory_mode="Dedicated_Sram",
                    output_dir=Path("artifacts/compiled"))
    target = {}
    cli_cache, cli_optimise = args.cache_size, args.optimise
    if args.config is not None:
        import yaml

        args.config = args.config.expanduser().resolve()
        try:
            raw = yaml.safe_load(args.config.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("YAML must contain a mapping")
            target, output = raw.get("target", {}), raw.get("output", {})
            if not isinstance(target, dict) or not isinstance(output, dict):
                raise ValueError("target and output must be mappings")
            values = dict(input=raw.get("input"), target=target.get("accelerator"),
                          vela_ini=target.get("vela_ini"), system_config=target.get("system_config"),
                          memory_mode=target.get("memory_mode", "Sram_Only"),
                          output_dir=output.get("directory"),
                          name=output.get("name"))
            for key, value in values.items():
                if getattr(args, key) is not None or value is None:
                    continue
                if key in {"input", "vela_ini", "output_dir"}:
                    if not isinstance(value, str) or not value.strip():
                        raise ValueError(f"{key} must be a non-empty path string")
                    value = Path(value).expanduser()
                    if not value.is_absolute():
                        value = args.config.parent / value
                elif not isinstance(value, str) or not value.strip():
                    raise ValueError(f"{key} must be a non-empty string")
                setattr(args, key, value)
        except (OSError, ValueError, yaml.YAMLError, argparse.ArgumentTypeError) as error:
            parser.error(f"Invalid config {args.config}: {error}")
    for key, value in defaults.items():
        if getattr(args, key) is None:
            setattr(args, key, value)
    for key in ("input", "vela_ini", "system_config"):
        if getattr(args, key) is None:
            parser.error(f"{key} is required via CLI or --config")
    from pt2pte.config import resolve_vela_flags

    try:
        args.vela_flags, args.cache_size, args.optimise = resolve_vela_flags(
            target, cache_size=cli_cache, optimise=cli_optimise,
            default_cache=131072 if args.config is None else None,
        )
    except ValueError as error:
        parser.error(str(error))
    for path in (args.input, args.vela_ini):
        if not path.expanduser().is_file():
            parser.error(f"File not found: {path}")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    source, ini = args.input.expanduser().resolve(), args.vela_ini.expanduser().resolve()
    name = build_name(args.name or source.stem, args.target, args.memory_mode,
                      args.cache_size, args.system_config)
    folder = args.output_dir.expanduser().resolve() / name / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    folder.mkdir(parents=True, exist_ok=False)
    snapshot = folder / "vela.ini"
    shutil.copyfile(ini, snapshot)
    log = folder / f"{name}.performance.log"
    manifest = dict(config=str(args.config) if args.config else None, input=str(source), target=args.target, memory_mode=args.memory_mode,
                    cache_bytes=args.cache_size, system_config=args.system_config,
                    optimise=args.optimise, original_ini=str(ini), ini_snapshot=str(snapshot),
                    status="running", command=sys.argv, output_dir=str(folder))
    report = folder / f"{name}.report.json"

    def save_report():
        report.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")

    save_report()
    print(f"Compiling quantized PT2: {source}\nPerformance log: {log}", flush=True)
    try:
        with capture_log(log):
            import torch
            # Register decomposed quantization operators before torch.export.load.
            import torchao.quantization.pt2e.quantize_pt2e  # noqa: F401
            from executorch.backends.arm.ethosu import EthosUCompileSpec, EthosUPartitioner
            from executorch.backends.cortex_m.passes.cortex_m_pass_manager import CortexMPassManager
            from executorch.backends.cortex_m.target_config import CortexM, CortexMTargetConfig
            from executorch.exir import EdgeCompileConfig, ExecutorchBackendConfig, to_edge_transform_and_lower
            from .pipeline import _save_program, _write_delegation_info

            quantized = torch.export.load(source)
            targets = [str(n.target) for n in quantized.graph.nodes if n.op == "call_function"]
            if not any("quantized_decomposed" in t for t in targets):
                raise ValueError("Expected a PT2E quantized ExportedProgram containing quantized_decomposed operators; checkpoints, TOSA and already-lowered PTE are not supported")
            flags = list(args.vela_flags)
            for diagnostic in ("--verbose-config", "--verbose-cycle-estimate", "--verbose-performance"):
                if diagnostic not in flags:
                    flags.append(diagnostic)
            manifest["vela_flags"] = flags
            manifest["versions"] = {x: importlib.metadata.version(x)
                                     for x in ("torch", "torchao", "executorch", "ethos-u-vela")}
            spec = EthosUCompileSpec(target=args.target, system_config=args.system_config,
                                    memory_mode=args.memory_mode, config_ini=str(snapshot), extra_flags=flags)
            intermediate = folder / "intermediate"
            intermediate.mkdir()
            spec.dump_intermediate_artifacts_to(str(intermediate))
            edge = to_edge_transform_and_lower(quantized, partitioner=[EthosUPartitioner(spec)],
                                              compile_config=EdgeCompileConfig(_check_ir_validity=False))
            manifest["delegation"] = _write_delegation_info(edge.exported_program().graph_module,
                                                           folder / "delegation_info.txt")
            if manifest["delegation"]["delegated_subgraphs"] == 0:
                raise RuntimeError("No Ethos-U subgraph was compiled")
            cpu = CortexM.M85 if "u85" in args.target.lower() else CortexM.M55
            edge._edge_programs["forward"] = CortexMPassManager(
                edge.exported_program(), target_config=CortexMTargetConfig(cpu=cpu)).transform()
            (folder / "lowered_graph.txt").write_text(str(edge.exported_program().graph_module.graph))
            program = edge.to_executorch(config=ExecutorchBackendConfig(extract_delegate_segments=False))
            pte = folder / f"{name}.pte"
            _save_program(program, pte)
            manifest["pte"] = str(pte)
            manifest["pte_bytes"] = pte.stat().st_size
            summaries = sorted(intermediate.rglob("*summary*.csv"))
            if not summaries:
                raise RuntimeError("PTE emitted but Vela summary CSV is missing; inspect compiler log")
            estimates = []
            for i, summary in enumerate(summaries):
                destination = folder / f"{name}.delegate{i}.summary.csv"
                shutil.copyfile(summary, destination)
                with summary.open() as handle:
                    rows = list(csv.DictReader(handle))
                estimates.append(dict(source=str(summary), csv=str(destination), rows=rows))
            for i, detail in enumerate(sorted(intermediate.rglob("*per-layer*.csv"))):
                shutil.copyfile(detail, folder / f"{name}.delegate{i}.per-layer.csv")
            manifest["vela_estimates"] = estimates
            manifest["status"] = "complete"
    except Exception as error:
        with log.open("a") as handle:
            traceback.print_exc(file=handle)
        manifest.update(status="failed", error=str(error))
        save_report()
        print(f"Compilation failed: {error}\nDetails: {log}", file=sys.stderr)
        return 1
    save_report()
    print(f"PTE: {manifest['pte']}\nReport: {report}")
    for estimate in manifest["vela_estimates"]:
        for row in estimate["rows"]:
            print("Vela estimate: " + ", ".join(f"{k}={row[k]}" for k in
                  ("cycles_total", "sram_memory_used", "dram_memory_used", "dram_total_bytes") if k in row))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
