"""Capture Grove Vision AI V2 Wav2Letter telemetry and decoded text."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys
import time

PREFIXES = {
    "WE2_CLOCK", "WE2_SINGLE", "WE2_PMU", "WE2_PERF", "WE2_ERROR",
    "ASR_FIXED", "ASR_LIVE", "ASR_TEXT", "ASR_READY", "ASR_GAP",
}
FIELDS = re.compile(r'(\w+)=(?:"([^"]*)"|(\S+))')


def parse(line):
    prefix, _, rest = line.partition(" ")
    if prefix not in PREFIXES:
        return None
    record = {}
    for key, quoted, bare in FIELDS.findall(rest):
        record[key] = int(bare) if re.fullmatch(r"-?\d+", bare) else bare or quoted
    if prefix == "WE2_ERROR":
        record["message"] = rest
    return prefix, record


def capture(device, seconds, raw_log, messages, serial_errors):
    deadline = time.monotonic() + seconds
    pending = b""
    errors = []
    while time.monotonic() < deadline:
        try:
            with device() as connection:
                while time.monotonic() < deadline:
                    chunk = connection.read(4096)
                    if not chunk:
                        continue
                    raw_log.write(chunk)
                    raw_log.flush()
                    *lines, pending = (pending + chunk).split(b"\n")
                    for raw in lines:
                        line = raw.decode("ascii", errors="replace").rstrip("\r")
                        event = parse(line)
                        if event is None:
                            continue
                        prefix, record = event
                        messages[prefix].append(record)
                        if prefix == "ASR_FIXED":
                            print(f'ASR_TEXT pass={record.get("pass", "?")} text="{record.get("text", "")}"',
                                  flush=True)
                        elif prefix in {"ASR_LIVE", "ASR_TEXT", "WE2_ERROR", "ASR_GAP"}:
                            print(line, flush=True)
                    if len(pending) > 8192:
                        pending = b""
        except serial_errors as error:
            description = str(error)
            if not errors or errors[-1] != description:
                errors.append(description)
                print(f"Serial connection: {description}", file=sys.stderr, flush=True)
            pending = b""
            time.sleep(min(.25, max(0.0, deadline - time.monotonic())))
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default="COM9")
    parser.add_argument("--baudrate", type=int, default=921600)
    parser.add_argument("--mode", choices=("fixed", "live"), required=True)
    parser.add_argument("--duration", type=float, default=30)
    parser.add_argument("--out", type=Path, default=Path("measurements"))
    args = parser.parse_args()
    if not 0 < args.duration < float("inf") or args.baudrate <= 0:
        parser.error("Duration and baudrate must be positive and finite")
    try:
        import serial
    except ImportError:
        print("Install serial dependencies with: python -m pip install -r requirements.txt", file=sys.stderr)
        return 2

    args.out.mkdir(parents=True, exist_ok=True)
    messages = defaultdict(list)
    errors = []
    print(f"Capturing {args.port} at {args.baudrate} baud. Press the board Reset button.", flush=True)
    try:
        with (args.out / "serial.log").open("wb") as raw:
            errors = capture(
                lambda: serial.Serial(args.port, args.baudrate, timeout=.15, rtscts=False, dsrdtr=False),
                args.duration, raw, messages, (serial.SerialException, OSError),
            )
    except KeyboardInterrupt:
        pass
    expected = f"ASR_{args.mode.upper()}"
    result = {
        "port": args.port,
        "baudrate": args.baudrate,
        "mode": args.mode,
        "duration_requested_seconds": args.duration,
        "mode_records": len(messages.get(expected, [])),
        "pmu_groups": sorted({row["group"] for row in messages["WE2_PMU"]
                              if isinstance(row.get("group"), int)}),
        "serial_errors": errors,
        "counts": {kind: len(rows) for kind, rows in sorted(messages.items())},
        "telemetry": dict(sorted(messages.items())),
    }
    (args.out / "summary.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f'Captured {result["mode_records"]} {expected} records to {args.out}', flush=True)
    if not result["mode_records"]:
        print(f"No {expected} records received. Check the port and firmware mode, then reset the board.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
