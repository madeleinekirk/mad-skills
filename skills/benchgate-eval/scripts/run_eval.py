#!/usr/bin/env python3
"""Run a BenchGate eval suite against a model/prompt target and save raw results as JSON.

BenchGate is wired in through one command template (--cmd or $BENCHGATE_CMD). The command
must write a results JSON file (see references/metrics.md) to the {out} path. Placeholders:
{suite} {model} {prompt} {out}. Use --mock to produce deterministic fake scores instead,
which is only for testing the pipeline.

Exit codes: 0 ok, 2 bad input or configuration, 3 the BenchGate command failed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _results import SCHEMA_VERSION, ResultsError, save_json, validate_results  # noqa: E402

DEFAULT_TIMEOUT_S = 1800


def load_suite(path: Path) -> dict[str, Any]:
    """Read a suite YAML file and check the fields this script relies on."""
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise ResultsError("PyYAML is required: pip install pyyaml") from exc
    try:
        suite = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ResultsError(f"suite file not found: {path}") from exc
    except yaml.YAMLError as exc:
        raise ResultsError(f"suite file {path} is not valid YAML ({exc})") from exc
    if not isinstance(suite, dict) or not isinstance(suite.get("tasks"), list):
        raise ResultsError(f"suite file {path} needs a 'tasks' list")
    for task in suite["tasks"]:
        if not isinstance(task, dict) or not task.get("name") or not task.get("metrics"):
            raise ResultsError(f"suite file {path}: every task needs 'name' and 'metrics'")
    suite.setdefault("suite", path.stem)
    return suite


def mock_score(suite: str, task: str, metric: str, drift: float, lower_is_better: bool) -> float:
    """Deterministic fake score. Independent of model/prompt.

    Quality is 80-95 plus `drift`; positive drift means better for every metric, so a
    lower-is-better metric reports 100 minus that quality.
    """
    digest = hashlib.sha256(f"{suite}|{task}|{metric}".encode()).digest()
    quality = 80 + (int.from_bytes(digest[:4], "big") % 1501) / 100 + drift
    value = 100 - quality if lower_is_better else quality
    return round(min(100.0, max(0.0, value)), 2)


def mock_body(suite: dict[str, Any], drift: float) -> dict[str, Any]:
    """Build results from the suite definition without calling BenchGate."""
    lower = set(suite.get("lower_is_better", []))
    tasks = {
        t["name"]: {
            "n_cases": t.get("cases", 0),
            "metrics": {
                m: mock_score(suite["suite"], t["name"], m, drift, m in lower) for m in t["metrics"]
            },
        }
        for t in suite["tasks"]
    }
    return {"tasks": tasks}


def run_command(template: str, values: dict[str, str], cwd: Path | None, timeout: int) -> dict:
    """Run the BenchGate command and return the JSON object it wrote to {out}."""
    out_file = Path(values["out"])
    argv = [part.format(**values) for part in shlex.split(template)]
    try:
        proc = subprocess.run(argv, cwd=cwd, timeout=timeout, check=False)  # noqa: S603
    except FileNotFoundError as exc:
        raise RuntimeError(f"BenchGate command not found: {argv[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"BenchGate command timed out after {timeout}s") from exc
    if proc.returncode != 0:
        raise RuntimeError(f"BenchGate command exited with status {proc.returncode}")
    if not out_file.exists():
        raise RuntimeError(f"BenchGate command did not write {out_file}")
    try:
        data = json.loads(out_file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ResultsError(f"BenchGate output is not valid JSON ({exc})") from exc
    if not isinstance(data, dict) or "tasks" not in data:
        raise ResultsError("BenchGate output must be a JSON object with a 'tasks' key")
    return data


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run a BenchGate eval suite and save raw results as JSON.",
        epilog="Exit codes: 0 ok, 2 bad input or configuration, 3 BenchGate command failed.",
    )
    parser.add_argument("--suite", required=True, type=Path, help="suite YAML file")
    parser.add_argument("--model", required=True, help="target model (key from your config)")
    parser.add_argument("--prompt", required=True, help="target prompt name or version")
    parser.add_argument("--out", required=True, type=Path, help="where to write raw results JSON")
    parser.add_argument(
        "--cmd",
        default=os.environ.get("BENCHGATE_CMD"),
        help="BenchGate command template with {suite} {model} {prompt} {out} "
        "(default: $BENCHGATE_CMD)",
    )
    parser.add_argument("--cwd", type=Path, help="directory to run the command in")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_S, help="seconds")
    parser.add_argument("--mock", action="store_true", help="fake scores; pipeline testing only")
    parser.add_argument(
        "--mock-drift", type=float, default=0.0, help="quality shift in points (negative = worse)"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    started = datetime.now(UTC)
    clock = time.monotonic()
    try:
        suite = load_suite(args.suite)
        if args.mock:
            body = mock_body(suite, args.mock_drift)
            runner = "mock"
        else:
            if not args.cmd:
                print(
                    "error: no BenchGate command. Pass --cmd or set BENCHGATE_CMD, e.g. "
                    "'uv run benchgate run --suite {suite} --model {model} "
                    "--prompt {prompt} --out {out}'. Use --mock only to test the pipeline.",
                    file=sys.stderr,
                )
                return 2
            with tempfile.TemporaryDirectory() as tmp:
                values = {
                    "suite": str(args.suite),
                    "model": args.model,
                    "prompt": args.prompt,
                    "out": str(Path(tmp) / "benchgate_raw.json"),
                }
                try:
                    body = run_command(args.cmd, values, args.cwd, args.timeout)
                except RuntimeError as exc:
                    print(f"error: {exc}", file=sys.stderr)
                    return 3
            runner = "cmd"
        results = {
            "schema_version": SCHEMA_VERSION,
            "suite": suite["suite"],
            "target": {"model": args.model, "prompt": args.prompt},
            "run": {
                "runner": runner,
                "started_at": started.isoformat(timespec="seconds"),
                "duration_s": round(time.monotonic() - clock, 2),
                **body.get("run", {}),
            },
            "lower_is_better": body.get("lower_is_better", suite.get("lower_is_better", [])),
            "tasks": body["tasks"],
        }
        validate_results(results, "BenchGate output")
    except ResultsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    save_json(args.out, results)
    label = " (MOCK scores, not a real eval)" if runner == "mock" else ""
    print(f"wrote {args.out}: {len(results['tasks'])} tasks{label}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
