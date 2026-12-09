"""Shared fixtures for the repo-preflight tests: fixture repos built in tmp_path.

The fake secrets below are assembled from pieces at import time, so no complete token (and no
conflict marker) exists as a literal in any tracked file. That keeps the secrets scan of this
repo itself clean. See "Keeping this repo's own scan clean" in
skills/repo-preflight/references/checks.md.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
PREFLIGHT_SCRIPTS = REPO_ROOT / "skills" / "repo-preflight" / "scripts"
sys.path.insert(0, str(PREFLIGHT_SCRIPTS))

FAKE = SimpleNamespace(
    anthropic="sk-ant-" + "FAKE" * 8,
    openai="sk-proj-" + "FAKE1234" * 5,
    aws_key="AKIA" + "FAKEFAKEFAKE1234",
    aws_secret="FAKE" * 10,
    github="ghp_" + "FAKE" * 9,
    private_key_header="-----BEGIN " + "RSA PRIVATE KEY-----",
    marker="preflight: " + "allow-secret",
)
CONFLICT = SimpleNamespace(start="<" * 7 + " HEAD", mid="=" * 7, end=">" * 7 + " feature")

CLEAN_FILES: dict[str, str | bytes] = {
    "pyproject.toml": (
        '[project]\nname = "clean"\nversion = "0.1.0"\n\n[tool.ruff]\nline-length = 100\n'
    ),
    "app.py": '"""App."""\n\n\ndef add(a: int, b: int) -> int:\n    return a + b\n',
    "tests/test_app.py": "def test_ok() -> None:\n    assert 1 + 1 == 2\n",
    "README.md": "# clean\n\nRun `app.py` to add numbers.\n",
    ".gitignore": ".venv/\n__pycache__/\n.env\nruns.log\n",
}


def git(root: Path, *args: str) -> str:
    proc = subprocess.run(
        [
            "git",
            "-c", "commit.gpgsign=false",
            "-c", "user.name=Test",
            "-c", "user.email=test@example.com",
            *args,
        ],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )  # fmt: skip
    return proc.stdout.strip()


def write_files(root: Path, files: dict[str, str | bytes]) -> None:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")


def write_exe(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)


@pytest.fixture(autouse=True)
def _not_nested(monkeypatch: pytest.MonkeyPatch) -> None:
    """A preflight run on this repo sets this variable for its pytest child."""
    monkeypatch.delenv("PREFLIGHT_RUNNING", raising=False)


@pytest.fixture
def fake() -> SimpleNamespace:
    return FAKE


@pytest.fixture
def conflict() -> SimpleNamespace:
    return CONFLICT


@pytest.fixture
def make_repo(tmp_path: Path) -> Callable[..., Path]:
    """Build a fixture repo: clean files plus overrides (None deletes a file)."""
    count = 0

    def build(
        overrides: dict[str, str | bytes | None] | None = None,
        *,
        use_git: bool = True,
        commit: bool = True,
        branch: str = "main",
        force_add: bool = False,
    ) -> Path:
        nonlocal count
        count += 1
        root = tmp_path / f"repo{count}"
        root.mkdir()
        files = dict(CLEAN_FILES)
        for rel, content in (overrides or {}).items():
            if content is None:
                files.pop(rel, None)
            else:
                files[rel] = content
        write_files(root, files)
        if use_git:
            git(root, "init", "-q", "-b", branch)
            if commit:
                git(root, "add", "-A", *(["-f"] if force_add else []))
                git(root, "commit", "-q", "-m", "initial")
        return root

    return build


@pytest.fixture
def git_cmd() -> Callable[..., str]:
    return git


@pytest.fixture
def env_without_path_tools() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k != "PREFLIGHT_RUNNING"}
