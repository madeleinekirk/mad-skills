"""Shared helpers for the benchgate-eval scripts: results schema, load and save.

Raw results (schema_version 1) look like::

    {
      "schema_version": 1,
      "suite": "sample_suite",
      "target": {"model": "example-model", "prompt": "incident@1.0.0"},
      "run": {"runner": "cmd", "started_at": "...", "duration_s": 12.3},
      "lower_is_better": ["hallucination_rate"],
      "tasks": {"incident_summary": {"n_cases": 40, "metrics": {"accuracy": 91.2}}}
    }

All metric values are scores on a 0-100 scale.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1


class ResultsError(ValueError):
    """Raised when a results or baseline file is missing or malformed."""


def validate_results(data: object, source: str = "results") -> dict[str, Any]:
    """Check the structure of a results dict and return it unchanged."""
    if not isinstance(data, dict):
        raise ResultsError(f"{source}: top level must be a JSON object")
    version = data.get("schema_version")
    if version != SCHEMA_VERSION:
        raise ResultsError(f"{source}: schema_version must be {SCHEMA_VERSION}, got {version!r}")
    tasks = data.get("tasks")
    if not isinstance(tasks, dict) or not tasks:
        raise ResultsError(f"{source}: 'tasks' must be a non-empty object")
    for task_name, task in tasks.items():
        metrics = task.get("metrics") if isinstance(task, dict) else None
        if not isinstance(metrics, dict) or not metrics:
            raise ResultsError(f"{source}: task {task_name!r} needs a non-empty 'metrics' object")
        for metric, value in metrics.items():
            is_number = isinstance(value, int | float) and not isinstance(value, bool)
            if not is_number or not 0 <= value <= 100:
                raise ResultsError(
                    f"{source}: {task_name}.{metric} must be a number from 0 to 100, got {value!r}"
                )
    lower = data.get("lower_is_better", [])
    if not isinstance(lower, list) or not all(isinstance(m, str) for m in lower):
        raise ResultsError(f"{source}: 'lower_is_better' must be a list of metric names")
    return data


def load_results(path: str | Path, label: str = "results") -> dict[str, Any]:
    """Read and validate a results JSON file."""
    file = Path(path)
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ResultsError(f"{label}: file not found: {file}") from exc
    except json.JSONDecodeError as exc:
        raise ResultsError(f"{label}: {file} is not valid JSON ({exc})") from exc
    return validate_results(data, f"{label} ({file})")


def save_json(path: str | Path, data: dict[str, Any]) -> None:
    """Write JSON atomically so a crash never leaves a half-written file."""
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=file.parent, prefix=file.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(tmp, file)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
