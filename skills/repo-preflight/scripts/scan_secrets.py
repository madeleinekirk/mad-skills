#!/usr/bin/env python3
"""Scan staged or tracked files of a git repo for committed secrets.

Detects Anthropic, OpenAI, AWS and GitHub credentials, PEM private key headers and committed
.env files. Uses gitleaks when it is installed and falls back to a built-in regex scanner.
A secret is never printed in full: everything but its last 4 characters is masked.

A line that carries the marker "preflight: allow-secret" is suppressed. Suppressed findings
are still counted and listed so exceptions are never invisible.

Exit codes: 0 no findings, 1 at least one unsuppressed finding, 2 bad usage.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

ALLOW_MARKER = "preflight: allow-secret"
MAX_BYTES = 5 * 1024 * 1024  # larger files are not content-scanned (preflight flags them anyway)
MAX_MASK_STARS = 12
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".tox", ".mypy_cache"}
ENV_EXAMPLE_SUFFIXES = {"example", "sample", "template", "dist", "tpl", "defaults"}
GITLEAKS_TIMEOUT_SECONDS = 120


def _has_digit_or_upper(value: str) -> bool:
    """Real keys are mixed-case alphanumerics; plain hyphenated lowercase words are not."""
    return any(c.isdigit() or c.isupper() for c in value)


@dataclass(frozen=True)
class Rule:
    id: str
    description: str
    pattern: re.Pattern[str]
    group: int = 0
    check: Callable[[str], bool] | None = None
    mask_value: bool = True


RULES: tuple[Rule, ...] = (
    Rule(
        "anthropic-api-key",
        "Anthropic API key",
        re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    ),
    Rule(
        "openai-api-key",
        "OpenAI API key",
        re.compile(r"(?<![A-Za-z0-9_\-])sk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{32,}"),
        check=_has_digit_or_upper,
    ),
    Rule(
        "aws-access-key-id",
        "AWS access key ID",
        re.compile(r"(?<![A-Z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Z0-9])"),
    ),
    Rule(
        "aws-secret-access-key",
        "AWS secret access key",
        re.compile(
            r"(?i)aws_?secret_?access_?key[\"']?\s*[=:]\s*[\"']?([A-Za-z0-9/+=]{40})"
            r"(?![A-Za-z0-9/+=])"
        ),
        group=1,
    ),
    Rule(
        "github-token",
        "GitHub token",
        re.compile(r"(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})"),
    ),
    Rule(
        "private-key",
        "PEM private key",
        re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"),
        mask_value=False,
    ),
)
RULE_DESCRIPTIONS = {r.id: r.description for r in RULES} | {"env-file": "committed .env file"}


class ScanError(Exception):
    """The scan could not run (not a git repo, git missing)."""


@dataclass
class Finding:
    rule: str
    description: str
    path: str
    line: int  # 0 when the finding is about the file as a whole
    masked: str
    suppressed: bool = False

    @property
    def location(self) -> str:
        return f"{self.path}:{self.line}" if self.line else self.path


@dataclass
class ScanResult:
    mode: str
    engine: str
    files_scanned: int = 0
    findings: list[Finding] = field(default_factory=list)
    note: str | None = None

    @property
    def active(self) -> list[Finding]:
        return [f for f in self.findings if not f.suppressed]

    @property
    def suppressed(self) -> list[Finding]:
        return [f for f in self.findings if f.suppressed]


def mask(secret: str) -> str:
    """Hide everything except the last 4 characters (at most 12 stars are shown)."""
    if len(secret) <= 4:
        return "*" * len(secret)
    return "*" * min(len(secret) - 4, MAX_MASK_STARS) + secret[-4:]


def is_env_file(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    if name == ".env":
        return True
    if name.startswith(".env."):
        return name.rsplit(".", 1)[-1].lower() not in ENV_EXAMPLE_SUFFIXES
    return False


def scan_text(rel: str, text: str) -> list[Finding]:
    """Run the built-in rules over one file's text."""
    findings: list[Finding] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        suppressed = ALLOW_MARKER in line
        taken: list[tuple[int, int]] = []
        for rule in RULES:
            for m in rule.pattern.finditer(line):
                start, end = m.span()
                if any(start < e and s < end for s, e in taken):
                    continue  # already reported by an earlier, more specific rule
                secret = m.group(rule.group)
                if rule.check and not rule.check(secret):
                    continue
                taken.append((start, end))
                masked = mask(secret) if rule.mask_value else "(PEM private key header)"
                findings.append(Finding(rule.id, rule.description, rel, lineno, masked, suppressed))
    return findings


# --- git plumbing -------------------------------------------------------------------------


def git_run(root: Path, *args: str) -> subprocess.CompletedProcess[bytes] | None:
    try:
        return subprocess.run(
            ["git", "-c", "core.quotepath=off", *args],
            cwd=root,
            capture_output=True,
            check=False,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def is_git_repo(root: Path) -> bool:
    proc = git_run(root, "rev-parse", "--is-inside-work-tree")
    return proc is not None and proc.returncode == 0 and proc.stdout.strip() == b"true"


def split_z(data: bytes) -> list[str]:
    return [p.decode("utf-8", "surrogateescape") for p in data.split(b"\0") if p]


def tracked_files(root: Path) -> list[str]:
    proc = git_run(root, "ls-files", "-z")
    if proc is None or proc.returncode != 0:
        raise ScanError("git ls-files failed")
    return split_z(proc.stdout)


def staged_files(root: Path) -> list[str]:
    proc = git_run(
        root, "diff", "--cached", "--name-only", "-z", "--relative", "--diff-filter=ACMR"
    )
    if proc is None or proc.returncode != 0:
        raise ScanError("git diff --cached failed")
    return split_z(proc.stdout)


def walk_files(root: Path) -> list[str]:
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            out.append((Path(dirpath) / name).relative_to(root).as_posix())
    return out


def _read_entries(root: Path, mode: str) -> tuple[list[str], dict[str, bytes]]:
    """Return (all candidate paths, content of the scannable ones)."""
    git = is_git_repo(root)
    if mode == "staged":
        if not git:
            raise ScanError("--staged needs a git repository")
        paths = staged_files(root)
    else:
        paths = tracked_files(root) if git else walk_files(root)
    contents: dict[str, bytes] = {}
    for rel in paths:
        if mode == "staged":
            proc = git_run(root, "show", f":{rel}")
            data = proc.stdout if proc is not None and proc.returncode == 0 else None
        else:
            file = root / rel
            try:
                data = (
                    file.read_bytes()
                    if file.is_file() and file.stat().st_size <= MAX_BYTES
                    else None
                )
            except OSError:
                data = None
        if data is None or len(data) > MAX_BYTES or b"\0" in data[:8192]:
            continue
        contents[rel] = data
    return paths, contents


# --- engines ------------------------------------------------------------------------------


def _builtin(contents: dict[str, bytes]) -> list[Finding]:
    findings: list[Finding] = []
    for rel, data in contents.items():
        findings.extend(scan_text(rel, data.decode("utf-8", "replace")))
    return findings


def _gitleaks(binary: str, contents: dict[str, bytes]) -> list[Finding]:
    """Run gitleaks over a temporary copy of the files. Raises ScanError if it misbehaves."""
    with tempfile.TemporaryDirectory(prefix="preflight-gitleaks-") as tmp:
        src = Path(tmp) / "src"
        for rel, data in contents.items():
            target = src / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        src.mkdir(exist_ok=True)
        report = Path(tmp) / "report.json"
        cmd = [binary, "detect", "--no-git", "--source", str(src), "--report-format", "json"]
        cmd += ["--report-path", str(report), "--no-banner", "--exit-code", "0"]
        try:
            proc = subprocess.run(
                cmd, capture_output=True, check=False, timeout=GITLEAKS_TIMEOUT_SECONDS
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ScanError(f"gitleaks could not run ({type(exc).__name__})") from exc
        if proc.returncode not in (0, 1):
            raise ScanError(f"gitleaks exited with status {proc.returncode}")
        try:
            raw = json.loads(report.read_text()) if report.exists() else []
        except (OSError, ValueError) as exc:
            raise ScanError("gitleaks wrote an unreadable report") from exc
    findings: list[Finding] = []
    for item in raw or []:
        try:
            rel = Path(item["File"]).resolve().relative_to(src.resolve()).as_posix()
        except (KeyError, ValueError):
            rel = Path(str(item.get("File", "?"))).name
        line = int(item.get("StartLine") or 0)
        lines = contents.get(rel, b"").decode("utf-8", "replace").splitlines()
        text = lines[line - 1] if 0 < line <= len(lines) else ""
        rule = str(item.get("RuleID", "gitleaks"))
        masked = mask(str(item["Secret"])) if item.get("Secret") else "(masked by gitleaks)"
        findings.append(
            Finding(rule, f"gitleaks rule {rule}", rel, line, masked, ALLOW_MARKER in text)
        )
    return findings


def scan(root: Path, mode: str = "all", engine: str = "auto") -> ScanResult:
    """Scan `root`. mode: "staged" (index content) or "all" (tracked files, working tree)."""
    if mode not in ("staged", "all"):
        raise ValueError(f"unknown mode {mode!r}")
    if engine not in ("auto", "builtin", "gitleaks"):
        raise ValueError(f"unknown engine {engine!r}")
    paths, contents = _read_entries(root, mode)
    result = ScanResult(mode=mode, engine="builtin", files_scanned=len(contents))
    binary = shutil.which("gitleaks") if engine in ("auto", "gitleaks") else None
    if engine == "gitleaks" and binary is None:
        raise ScanError("gitleaks is not installed")
    findings: list[Finding] | None = None
    if binary:
        try:
            findings = _gitleaks(binary, contents)
            result.engine = "gitleaks"
        except ScanError as exc:
            if engine == "gitleaks":
                raise
            result.note = f"{exc}; used the built-in scanner instead"
    if findings is None:
        findings = _builtin(contents)
    # committed .env files are a name-based finding that no content engine reports
    for rel in paths:
        if is_env_file(rel):
            findings.append(Finding("env-file", RULE_DESCRIPTIONS["env-file"], rel, 0, "(file)"))
    seen: set[tuple[str, str, int, str]] = set()
    for f in sorted(findings, key=lambda f: (f.path, f.line, f.rule)):
        key = (f.rule, f.path, f.line, f.masked)
        if key not in seen:
            seen.add(key)
            result.findings.append(f)
    return result


# --- CLI ----------------------------------------------------------------------------------


def render_text(result: ScanResult) -> str:
    head = f"engine: {result.engine}, {result.files_scanned} file(s) scanned ({result.mode})"
    lines = [f"scan_secrets: {len(result.active)} finding(s); {head}"]
    if result.note:
        lines.append(f"note: {result.note}")
    for f in result.active:
        lines.append(f"error  {f.rule:<22} {f.location}  {f.masked}")
    if result.suppressed:
        lines.append(f"allowed ({len(result.suppressed)} suppressed):")
        for f in result.suppressed:
            lines.append(f"allowed {f.rule:<21} {f.location}  {f.masked}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Scan staged or tracked files for committed secrets. Never prints a full "
        "secret. Exit 1 if an unsuppressed finding exists."
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--staged", action="store_true", help="scan the staged (index) content")
    group.add_argument(
        "--all", action="store_true", help="scan every tracked file (default); non-git: all files"
    )
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="repo root (default: cwd)")
    parser.add_argument(
        "--engine",
        choices=("auto", "builtin", "gitleaks"),
        default="auto",
        help="auto: gitleaks if installed, else built-in",
    )
    parser.add_argument("--json", action="store_true", help="print JSON instead of text")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = args.root.resolve()
    if not root.is_dir():
        print(f"scan_secrets: not a directory: {root}", file=sys.stderr)
        return 2
    try:
        result = scan(root, "staged" if args.staged else "all", args.engine)
    except ScanError as exc:
        print(f"scan_secrets: {exc}", file=sys.stderr)
        return 2
    if args.json:
        payload = {
            "mode": result.mode,
            "engine": result.engine,
            "files_scanned": result.files_scanned,
            "note": result.note,
            "findings": [asdict(f) for f in result.active],
            "suppressed": [asdict(f) for f in result.suppressed],
        }
        print(json.dumps(payload, indent=2))
    else:
        print(render_text(result))
    return 1 if result.active else 0


if __name__ == "__main__":
    sys.exit(main())
