from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parent.parent / "skills" / "benchgate-eval"
SCRIPTS = SKILL_DIR / "scripts"
EXAMPLES = SKILL_DIR / "examples"

sys.path.insert(0, str(SCRIPTS))


@pytest.fixture
def suite() -> Path:
    return EXAMPLES / "sample_suite.yaml"


@pytest.fixture
def baseline() -> Path:
    return EXAMPLES / "baseline.json"


@pytest.fixture
def run_script():
    """Run a script as a subprocess, the way a user or CI would."""

    def _run(name: str, *args: str | Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPTS / name), *map(str, args)],
            capture_output=True,
            text=True,
            check=False,
        )

    return _run


@pytest.fixture
def make_results(tmp_path: Path, run_script, suite: Path):
    """Create a mock results file with the given drift and return its path."""

    def _make(drift: float = 0.0, name: str = "results.json") -> Path:
        out = tmp_path / name
        proc = run_script(
            "run_eval.py", "--suite", suite, "--model", "m", "--prompt", "p",
            "--out", out, "--mock", "--mock-drift", str(drift),
        )  # fmt: skip
        assert proc.returncode == 0, proc.stderr
        return out

    return _make


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))
