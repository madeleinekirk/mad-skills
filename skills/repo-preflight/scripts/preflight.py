#!/usr/bin/env python3
"""Pre-commit / pre-push checks for a Python repo. Never fixes, commits or pushes.

Detects what the repo uses and runs only what is configured or installed: ruff, mypy or
pyright, pytest, a secrets scan, repo hygiene (large files, tracked junk, merge conflict
markers) and README freshness. Each check has a stable ID (RP001...) that
references/checks.md explains. A check that does not apply is reported as skipped, never
dropped silently.

Standard library only (Python 3.11+). Every run appends one line to runs.log next to
SKILL.md (use --no-log to skip). Warnings never fail the run.

Exit codes: 0 no errors, 1 at least one error, 2 bad usage.
"""

from __future__ import annotations

import argparse
import configparser
import fnmatch
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import scan_secrets

ERROR, WARNING = "error", "warning"
LARGE_FILE_BYTES = 5 * 1024 * 1024
TOOL_TIMEOUT_SECONDS = 300
MAX_DETAIL_LINES = 15
MAX_GROUPS = 10
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".tox", ".mypy_cache"}
RECURSION_ENV = "PREFLIGHT_RUNNING"

CHECK_TITLES: dict[str, str] = {
    "RP001": "ruff check",
    "RP002": "ruff format --check",
    "RP003": "type check (mypy / pyright)",
    "RP004": "pytest",
    "RP005": "secrets scan",
    "RP006": "large files",
    "RP007": "tracked files that .gitignore should cover",
    "RP008": "merge conflict markers",
    "RP009": "README freshness",
    "RP010": "README references exist",
}


@dataclass
class Finding:
    severity: str
    message: str
    location: str | None = None
    detail: list[str] = field(default_factory=list)
    fix: str | None = None


@dataclass
class CheckResult:
    id: str
    title: str
    findings: list[Finding] = field(default_factory=list)
    passes: list[str] = field(default_factory=list)
    skipped: str | None = None  # reason, e.g. "not configured"
    note: str | None = None
    suppressed: list[str] = field(default_factory=list)

    @property
    def errors(self) -> int:
        return sum(f.severity == ERROR for f in self.findings)

    @property
    def warnings(self) -> int:
        return sum(f.severity == WARNING for f in self.findings)

    @property
    def status(self) -> str:
        if self.skipped:
            return "SKIPPED"
        if self.errors:
            return "FAIL"
        return "WARN" if self.warnings else "PASS"

    def error(
        self,
        message: str,
        location: str | None = None,
        detail: list[str] | None = None,
        fix: str | None = None,
    ) -> None:
        self.findings.append(Finding(ERROR, message, location, detail or [], fix))

    def warn(
        self,
        message: str,
        location: str | None = None,
        detail: list[str] | None = None,
        fix: str | None = None,
    ) -> None:
        self.findings.append(Finding(WARNING, message, location, detail or [], fix))

    def skip(self, reason: str, note: str | None = None) -> CheckResult:
        self.skipped, self.note = reason, note
        return self


@dataclass
class Report:
    root: Path
    results: list[CheckResult]

    @property
    def errors(self) -> int:
        return sum(r.errors for r in self.results)

    @property
    def warnings(self) -> int:
        return sum(r.warnings for r in self.results)

    @property
    def skipped(self) -> int:
        return sum(1 for r in self.results if r.skipped)

    @property
    def verdict(self) -> str:
        return "FAIL" if self.errors else "PASS"


# --- helpers ------------------------------------------------------------------------------


class Ctx:
    """Facts about the repo under check, computed lazily and cached."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._is_git: bool | None = None
        self._files: list[str] | None = None
        self._pyproject: dict | None = None

    @property
    def is_git(self) -> bool:
        if self._is_git is None:
            self._is_git = scan_secrets.is_git_repo(self.root)
        return self._is_git

    @property
    def files(self) -> list[str]:
        """Tracked files (index) in a git repo, otherwise every file outside junk dirs."""
        if self._files is None:
            if self.is_git:
                self._files = [p for p in scan_secrets.tracked_files(self.root) if self.exists(p)]
            else:
                self._files = scan_secrets.walk_files(self.root)
        return self._files

    def exists(self, rel: str) -> bool:
        return (self.root / rel).is_file()

    @property
    def pyproject(self) -> dict:
        if self._pyproject is None:
            try:
                self._pyproject = tomllib.loads((self.root / "pyproject.toml").read_text("utf-8"))
            except (OSError, ValueError):
                self._pyproject = {}
        return self._pyproject

    def tool_table(self, name: str) -> dict | None:
        table = self.pyproject.get("tool", {}).get(name)
        return table if isinstance(table, dict) else None

    def has_file(self, *names: str) -> bool:
        return any((self.root / n).is_file() for n in names)

    def ini_section(self, filename: str, section: str) -> configparser.SectionProxy | None:
        parser = configparser.ConfigParser(interpolation=None)
        try:
            parser.read(self.root / filename, encoding="utf-8")
        except (configparser.Error, OSError):
            return None
        return parser[section] if parser.has_section(section) else None


def resolve_tool(name: str, root: Path) -> list[str] | None:
    """Find a tool: the repo's .venv, this interpreter's bin dir, PATH, then `python -m`."""
    candidates = [
        root / ".venv" / "bin" / name,
        root / ".venv" / "Scripts" / f"{name}.exe",
        Path(sys.executable).parent / name,
    ]
    for c in candidates:
        if c.is_file() and os.access(c, os.X_OK):
            return [str(c)]
    found = shutil.which(name)
    if found:
        return [found]
    if importlib.util.find_spec(name):
        return [sys.executable, "-m", name]
    return None


def run_tool(
    cmd: list[str], root: Path, extra_env: dict[str, str] | None = None
) -> tuple[int, str]:
    """Run a command; return (exit code, combined output). Exit code -1 means it did not finish."""
    env = {**os.environ, **(extra_env or {})}
    try:
        proc = subprocess.run(
            cmd,
            cwd=root,
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
            timeout=TOOL_TIMEOUT_SECONDS,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return -1, f"timed out after {TOOL_TIMEOUT_SECONDS}s"
    except OSError as exc:
        return -1, f"could not start {cmd[0]}: {exc}"
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def clip(lines: list[str], limit: int = MAX_DETAIL_LINES) -> list[str]:
    if len(lines) <= limit:
        return lines
    return [*lines[:limit], f"... and {len(lines) - limit} more"]


def lines_of(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.strip()]


# --- RP001 / RP002: ruff ------------------------------------------------------------------


def ruff_configured(ctx: Ctx) -> bool:
    return ctx.tool_table("ruff") is not None or ctx.has_file("ruff.toml", ".ruff.toml")


def _ruff_tool(ctx: Ctx, result: CheckResult) -> list[str] | None:
    tool = resolve_tool("ruff", ctx.root)
    if tool:
        return tool
    if ruff_configured(ctx):
        result.warn(
            "ruff is configured but not installed",
            fix="pip install ruff   (or: uv tool install ruff)",
        )
    else:
        result.skip("not configured", "no ruff config and ruff is not installed")
    return None


def check_ruff(ctx: Ctx) -> CheckResult:
    result = CheckResult("RP001", CHECK_TITLES["RP001"])
    tool = _ruff_tool(ctx, result)
    if tool is None:
        return result
    code, out = run_tool(
        [*tool, "check", "--no-cache", "--output-format", "concise", "."], ctx.root
    )
    if code == 0:
        result.passes.append("ruff check passed")
        return result
    hits = [ln for ln in lines_of(out) if re.match(r"^\S.*:\d+:\d+: ", ln)]
    msg = f"ruff check found {len(hits)} violation(s)" if hits else "ruff check failed"
    result.error(
        msg,
        detail=clip(hits or lines_of(out)),
        fix="ruff check --fix .   (review the diff; some fixes are unsafe)",
    )
    return result


def unformatted_files(output: str) -> list[str]:
    """File names from `ruff format --check`: old ("Would reformat: x") and new ("--> x:1:1")."""
    names: list[str] = []
    for line in output.splitlines():
        m = re.match(r"^Would reformat: (.+)$", line) or re.match(r"^\s*--> (.+?):\d+:\d+$", line)
        if m and m.group(1) not in names:
            names.append(m.group(1))
    return names


def check_ruff_format(ctx: Ctx) -> CheckResult:
    result = CheckResult("RP002", CHECK_TITLES["RP002"])
    tool = _ruff_tool(ctx, result)
    if tool is None:
        return result
    code, out = run_tool([*tool, "format", "--check", "--no-cache", "."], ctx.root)
    if code == 0:
        result.passes.append("ruff format --check passed")
        return result
    files = unformatted_files(out)
    msg = f"{len(files)} file(s) would be reformatted" if files else "ruff format --check failed"
    result.error(msg, detail=clip(files or lines_of(out)), fix="ruff format .")
    return result


# --- RP003: type checking -----------------------------------------------------------------


def _type_checkers(ctx: Ctx) -> list[str]:
    found: list[str] = []
    mypy_ini = ctx.ini_section("setup.cfg", "mypy") or ctx.ini_section("tox.ini", "mypy")
    if ctx.tool_table("mypy") is not None or ctx.has_file("mypy.ini", ".mypy.ini") or mypy_ini:
        found.append("mypy")
    if ctx.tool_table("pyright") is not None or ctx.has_file("pyrightconfig.json"):
        found.append("pyright")
    return found


def _mypy_has_files(ctx: Ctx) -> bool:
    table = ctx.tool_table("mypy")
    if table is not None and "files" in table:
        return True
    for name in ("mypy.ini", ".mypy.ini"):
        section = ctx.ini_section(name, "mypy")
        if section is not None and "files" in section:
            return True
    section = ctx.ini_section("setup.cfg", "mypy")
    return section is not None and "files" in section


def check_types(ctx: Ctx) -> CheckResult:
    result = CheckResult("RP003", CHECK_TITLES["RP003"])
    checkers = _type_checkers(ctx)
    if not checkers:
        return result.skip("not configured", "no mypy or pyright config found")
    for name in checkers:
        tool = resolve_tool(name, ctx.root)
        if tool is None:
            result.warn(f"{name} is configured but not installed", fix=f"pip install {name}")
            continue
        if name == "mypy":
            cmd = [*tool, "--no-color-output", "--cache-dir", os.devnull]
            cmd += [] if _mypy_has_files(ctx) else ["."]
        else:
            cmd = tool
        code, out = run_tool(cmd, ctx.root)
        if code == 0:
            result.passes.append(f"{name} passed")
        else:
            result.error(
                f"{name} reported problems",
                detail=clip(lines_of(out)),
                fix=f"{name}   (run from the repo root)",
            )
    return result


# --- RP004: pytest ------------------------------------------------------------------------


def has_tests(root: Path) -> bool:
    for _dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        if any(
            fnmatch.fnmatch(n, "test_*.py") or fnmatch.fnmatch(n, "*_test.py") for n in filenames
        ):
            return True
    return False


def check_pytest(ctx: Ctx) -> CheckResult:
    result = CheckResult("RP004", CHECK_TITLES["RP004"])
    if not has_tests(ctx.root):
        return result.skip("not configured", "no test_*.py or *_test.py files found")
    if os.environ.get(RECURSION_ENV):
        return result.skip("nested run", "pytest is already running this preflight")
    tool = resolve_tool("pytest", ctx.root)
    if tool is None:
        result.warn("tests exist but pytest is not installed", fix="pip install pytest")
        return result
    code, out = run_tool([*tool, "-q", "-p", "no:cacheprovider"], ctx.root, {RECURSION_ENV: "1"})
    summary = lines_of(out)[-1] if out else "pytest passed"
    if code == 0:
        result.passes.append(summary)
    elif code == 5:
        result.warn("pytest collected no tests", detail=clip(lines_of(out)))
    else:
        result.error(
            f"pytest failed: {summary}",
            detail=clip(lines_of(out)[-MAX_DETAIL_LINES:], MAX_DETAIL_LINES),
            fix="pytest -x -q   (stop at the first failure)",
        )
    return result


# --- RP005: secrets -----------------------------------------------------------------------


def check_secrets(ctx: Ctx) -> CheckResult:
    result = CheckResult("RP005", CHECK_TITLES["RP005"])
    if not ctx.is_git:
        return result.skip("not a git repo", "the scan covers staged and tracked files")
    try:
        scans = [scan_secrets.scan(ctx.root, "all"), scan_secrets.scan(ctx.root, "staged")]
    except scan_secrets.ScanError as exc:
        result.error(f"secrets scan could not run: {exc}")
        return result
    seen: set[tuple[str, str, int, str]] = set()
    for scanned in scans:
        for f in scanned.findings:
            key = (f.rule, f.path, f.line, f.masked)
            if key in seen:
                continue
            seen.add(key)
            if f.suppressed:
                result.suppressed.append(f"{f.location} {f.rule} {f.masked}")
            else:
                result.error(
                    f"{f.description}: {f.masked}",
                    location=f.location,
                    fix="remove it and rotate the credential; it is exposed once pushed. "
                    "Use an environment variable instead",
                )
    for scanned in scans:
        if scanned.note:
            result.note = scanned.note
    engine = scans[0].engine
    if not result.errors:
        result.passes.append(f"no secrets in {scans[0].files_scanned} tracked file(s) ({engine})")
    return result


# --- RP006 / RP007 / RP008: hygiene -------------------------------------------------------

JUNK_DIRS = {
    ".venv": "virtualenv",
    "venv": "virtualenv",
    "__pycache__": "Python bytecode cache",
    ".pytest_cache": "pytest cache",
    ".ruff_cache": "ruff cache",
    ".mypy_cache": "mypy cache",
    "node_modules": "node_modules",
}


def junk_key(rel: str) -> tuple[str, str] | None:
    """If a tracked path is something .gitignore should cover, return (group key, reason)."""
    parts = rel.split("/")
    for i, part in enumerate(parts[:-1]):
        if part in JUNK_DIRS:
            return "/".join(parts[: i + 1]) + "/", JUNK_DIRS[part]
    name = parts[-1]
    if name == ".DS_Store":
        return rel, "macOS metadata"
    if name.endswith((".pyc", ".pyo")):
        return rel, "compiled Python"
    if scan_secrets.is_env_file(rel):
        return rel, ".env file"
    return None


def check_large_files(ctx: Ctx) -> CheckResult:
    result = CheckResult("RP006", CHECK_TITLES["RP006"])
    big = []
    for rel in ctx.files:
        size = (ctx.root / rel).stat().st_size
        if size > LARGE_FILE_BYTES:
            big.append((rel, size))
    for rel, size in big:
        result.warn(
            f"{size / 1024 / 1024:.1f} MB is over the {LARGE_FILE_BYTES // 1024 // 1024} MB limit",
            location=rel,
            fix=f"git rm --cached {rel}   (then use Git LFS or keep it out of the repo)",
        )
    if not big:
        result.passes.append(f"no file over {LARGE_FILE_BYTES // 1024 // 1024} MB")
    return result


def check_tracked_junk(ctx: Ctx) -> CheckResult:
    result = CheckResult("RP007", CHECK_TITLES["RP007"])
    if not ctx.is_git:
        return result.skip("not a git repo", "needs the list of tracked files")
    groups: dict[str, tuple[str, int]] = {}
    for rel in ctx.files:
        hit = junk_key(rel)
        if hit:
            key, reason = hit
            groups[key] = (reason, groups.get(key, (reason, 0))[1] + 1)
    proc = scan_secrets.git_run(ctx.root, "ls-files", "-ci", "--exclude-standard", "-z")
    if proc is not None and proc.returncode == 0:
        for rel in scan_secrets.split_z(proc.stdout):
            if ctx.exists(rel) and not any(rel.startswith(k) or rel == k for k in groups):
                groups[rel] = ("matches a .gitignore rule", 1)
    for key, (reason, count) in sorted(groups.items())[:MAX_GROUPS]:
        what = f"{count} file(s), {reason}" if key.endswith("/") else reason
        result.warn(
            f"tracked but should be ignored ({what})",
            location=key,
            fix=f"git rm -r --cached {key}   (and add it to .gitignore)",
        )
    if len(groups) > MAX_GROUPS:
        result.warn(f"... and {len(groups) - MAX_GROUPS} more tracked paths that should be ignored")
    if not groups:
        result.passes.append("no tracked file that .gitignore should cover")
    return result


# built from pieces so this file never contains a marker line itself
MARK_START, MARK_MID, MARK_END = "<" * 7, "=" * 7, ">" * 7


def find_conflict_markers(text: str) -> list[int]:
    """Line numbers of conflict start markers that have a matching end marker later on."""
    lines = text.splitlines()
    hits: list[int] = []
    i = 0
    while i < len(lines):
        if lines[i] == MARK_START or lines[i].startswith(MARK_START + " "):
            mid = end = None
            for j in range(i + 1, len(lines)):
                if lines[j] == MARK_MID and mid is None:
                    mid = j
                elif lines[j] == MARK_END or lines[j].startswith(MARK_END + " "):
                    end = j
                    break
            if mid is not None and end is not None:
                hits.append(i + 1)
                i = end
        i += 1
    return hits


def check_conflict_markers(ctx: Ctx) -> CheckResult:
    result = CheckResult("RP008", CHECK_TITLES["RP008"])
    scanned = 0
    for rel in ctx.files:
        path = ctx.root / rel
        try:
            if path.stat().st_size > LARGE_FILE_BYTES:
                continue
            data = path.read_bytes()
        except OSError:
            continue
        if b"\0" in data[:8192]:
            continue
        scanned += 1
        for line in find_conflict_markers(data.decode("utf-8", "replace")):
            result.error(
                "unresolved merge conflict marker",
                location=f"{rel}:{line}",
                fix="resolve the conflict, then `git add` the file",
            )
    if not result.findings:
        result.passes.append(f"no conflict markers in {scanned} text file(s)")
    return result


# --- RP009 / RP010: README ----------------------------------------------------------------

BASE_REFS = ("origin/main", "origin/master", "main", "master")
DOC_DIRS = {"docs", "doc"}


def readme_path(ctx: Ctx) -> Path | None:
    for name in ("README.md", "readme.md", "Readme.md", "README.markdown"):
        if (ctx.root / name).is_file():
            return ctx.root / name
    return None


def is_code_path(rel: str) -> bool:
    parts = rel.split("/")
    name = parts[-1]
    if not name.endswith(".py") or name.startswith("test_") or name.endswith("_test.py"):
        return False
    return "tests" not in parts[:-1] and name != "conftest.py"


def _git_out(ctx: Ctx, *args: str) -> str | None:
    proc = scan_secrets.git_run(ctx.root, *args)
    if proc is None or proc.returncode != 0:
        return None
    return proc.stdout.decode("utf-8", "replace").strip()


def check_readme_fresh(ctx: Ctx) -> CheckResult:
    result = CheckResult("RP009", CHECK_TITLES["RP009"])
    if not ctx.is_git:
        return result.skip("not a git repo", "needs a base branch to diff against")
    if readme_path(ctx) is None:
        return result.skip("no README", "the repo has no README.md")
    if _git_out(ctx, "rev-parse", "--verify", "-q", "HEAD") is None:
        return result.skip("no commits", "nothing to diff against yet")
    base = None
    for ref in BASE_REFS:
        if _git_out(ctx, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}"):
            base = _git_out(ctx, "merge-base", "HEAD", ref)
            if base:
                break
    if base is None:
        return result.skip("no base ref", "none of origin/main, origin/master, main, master found")
    out = _git_out(ctx, "diff", "--name-only", "--relative", base)
    changed = [p for p in (out or "").splitlines() if p]
    code = [p for p in changed if is_code_path(p)]
    docs = [p for p in changed if p.rsplit("/", 1)[-1].lower().startswith("readme")]
    if code and not docs:
        result.warn(
            f"{len(code)} code file(s) changed since the base branch but no README did",
            detail=clip(code, 5),
            fix="update the README if behavior, flags or setup changed; ignore if it did not",
        )
    else:
        result.passes.append(
            "README changed along with the code" if code else "no code changes on this branch"
        )
    return result


FENCE = re.compile(r"^\s*(```|~~~)")
INLINE_CODE = re.compile(r"`([^`\n]+)`")
MD_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)[^)]*\)")
PATH_EXTS = (".py", ".sh", ".toml", ".yaml", ".yml", ".json", ".cfg", ".ini", ".txt", ".md")
SKIP_PREFIXES = ("http://", "https://", "mailto:", "#", "/", "~", "$", "-", "<", "@", "../")
SKIP_CHARS = set("<>{}*$|=\"'")
DOMAIN_LIKE = re.compile(r"^[\w-]+(\.[\w-]+)*\.(com|org|io|net|dev|ai|app|co)(/|$)")


def normalize_ref(token: str) -> str | None:
    """Turn a README token into a repo-relative path to look for, or None if not a path."""
    token = token.strip().strip(",;:()[]")
    token = re.sub(r"[?#].*$", "", token)
    token = re.sub(r":\d+(:\d+)?$", "", token)
    token = token.rstrip(".,:;")
    if token.startswith("./"):
        token = token[2:]
    if not token or token.startswith(SKIP_PREFIXES) or SKIP_CHARS & set(token):
        return None
    if "://" in token or DOMAIN_LIKE.match(token) or token.split("/")[0] in JUNK_DIRS:
        return None
    return token


def readme_refs(text: str) -> list[tuple[int, str, bool]]:
    """Return (line, path, strict). strict means an extension-bearing path; a path without one
    is only checked when its first folder exists, so `owner/repo` is not mistaken for a file."""
    refs: list[tuple[int, str, bool]] = []
    in_fence = False
    for lineno, line in enumerate(text.splitlines(), start=1):
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        tokens: list[tuple[str, bool]] = []  # (token, from a markdown link)
        if in_fence:
            tokens = [(t, False) for t in line.split()]
        else:
            tokens = [(m.group(1), True) for m in MD_LINK.finditer(line)]
            # link text is display only (often a shortened path); the target is checked above
            for m in INLINE_CODE.finditer(MD_LINK.sub(" ", line)):
                tokens.extend((t, False) for t in m.group(1).split())
        for raw, is_link in tokens:
            path = normalize_ref(raw)
            if path is None:
                continue
            has_ext = path.lower().endswith(PATH_EXTS)
            if in_fence and not has_ext:
                continue  # shell lines hold many non-repo paths; only check named files
            if not has_ext and "/" not in path and not is_link:
                continue
            refs.append((lineno, path, has_ext))
    return refs


def check_readme_refs(ctx: Ctx) -> CheckResult:
    result = CheckResult("RP010", CHECK_TITLES["RP010"])
    readme = readme_path(ctx)
    if readme is None:
        return result.skip("no README", "the repo has no README.md")
    basenames = {p.rsplit("/", 1)[-1] for p in ctx.files}
    checked = 0
    missing: dict[str, int] = {}
    for lineno, path, has_ext in readme_refs(readme.read_text("utf-8", "replace")):
        target = path.rstrip("/")
        if not has_ext and not (ctx.root / target.split("/")[0]).is_dir():
            continue
        checked += 1
        if (ctx.root / target).exists() or ("/" not in target and target in basenames):
            continue
        if ctx.is_git:
            ignored = scan_secrets.git_run(ctx.root, "check-ignore", "-q", "--", target)
            if ignored is not None and ignored.returncode == 0:
                continue  # generated file such as runs.log
        missing.setdefault(path, lineno)
    for path, lineno in missing.items():
        result.error(
            f"README references `{path}`, which does not exist",
            location=f"{readme.name}:{lineno}",
            fix="create it, correct the path, or remove the reference",
        )
    if not missing:
        result.passes.append(f"all {checked} file reference(s) in {readme.name} exist")
    return result


CHECKS: dict[str, Callable[[Ctx], CheckResult]] = {
    "RP001": check_ruff,
    "RP002": check_ruff_format,
    "RP003": check_types,
    "RP004": check_pytest,
    "RP005": check_secrets,
    "RP006": check_large_files,
    "RP007": check_tracked_junk,
    "RP008": check_conflict_markers,
    "RP009": check_readme_fresh,
    "RP010": check_readme_refs,
}


# --- running and reporting ----------------------------------------------------------------


def run_checks(root: Path, selected: list[str]) -> Report:
    ctx = Ctx(root)
    results: list[CheckResult] = []
    for check_id, func in CHECKS.items():
        if check_id not in selected:
            results.append(CheckResult(check_id, CHECK_TITLES[check_id]).skip("excluded by flags"))
            continue
        try:
            results.append(func(ctx))
        except Exception as exc:  # a broken check must not hide the others
            broken = CheckResult(check_id, CHECK_TITLES[check_id])
            broken.error(f"internal error: {type(exc).__name__}: {exc}")
            results.append(broken)
    return Report(root, results)


def render_markdown(report: Report) -> str:
    out = ["# repo-preflight report", ""]
    out.append(f"- Root: `{report.root}`")
    out.append(
        f"- Overall: **{report.verdict}** ({report.errors} error(s), "
        f"{report.warnings} warning(s), {report.skipped} skipped)"
    )
    allowed = sum(len(r.suppressed) for r in report.results)
    if allowed:
        out.append(f"- Allowed: {allowed} secret finding(s) suppressed by an inline marker (RP005)")
    out += ["", "| ID | Check | Result | Errors | Warnings |", "|---|---|---|---|---|"]
    for r in report.results:
        label = f"SKIPPED ({r.skipped})" if r.skipped else r.status
        out.append(f"| {r.id} | {r.title} | {label} | {r.errors} | {r.warnings} |")
    for r in report.results:
        out += ["", f"## {r.id} {r.title}: {r.status}", ""]
        if r.skipped:
            out.append(f"- skipped ({r.skipped})" + (f": {r.note}" if r.note else ""))
        for f in r.findings:
            where = f" `{f.location}`" if f.location else ""
            out.append(f"- {f.severity}{where}: {f.message}")
            out += [f"  - `{d}`" if not d.startswith("...") else f"  - {d}" for d in f.detail]
            if f.fix:
                out.append(f"  - fix: `{f.fix}`")
        for p in r.passes:
            out.append(f"- pass: {p}")
        if r.suppressed:
            out.append(f"- allowed ({len(r.suppressed)} suppressed):")
            out += [f"  - {s}" for s in r.suppressed]
        if r.note and not r.skipped:
            out.append(f"- note: {r.note}")
    return "\n".join(out)


def render_json(report: Report) -> str:
    payload = {
        "root": str(report.root),
        "result": report.verdict,
        "errors": report.errors,
        "warnings": report.warnings,
        "skipped": report.skipped,
        "checks": [
            {
                "id": r.id,
                "title": r.title,
                "status": r.status,
                "skipped": r.skipped,
                "note": r.note,
                "findings": [
                    {
                        "severity": f.severity,
                        "message": f.message,
                        "location": f.location,
                        "detail": f.detail,
                        "fix": f.fix,
                    }
                    for f in r.findings
                ],
                "passes": r.passes,
                "suppressed": r.suppressed,
            }
            for r in report.results
        ],
    }
    return json.dumps(payload, indent=2)


def append_run_log(path: Path, report: Report) -> None:
    ran = ",".join(r.id for r in report.results if not r.skipped) or "none"
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = (
        f"{stamp} root={report.root.name} errors={report.errors} warnings={report.warnings} "
        f"skipped={report.skipped} ran={ran} result={report.verdict}\n"
    )
    try:
        with path.open("a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError as exc:
        print(f"repo-preflight: could not write run log: {exc}", file=sys.stderr)


def parse_ids(value: str | None, parser: argparse.ArgumentParser, flag: str) -> list[str]:
    ids = [v.strip().upper() for v in (value or "").split(",") if v.strip()]
    unknown = [i for i in ids if i not in CHECKS]
    if unknown:
        parser.error(
            f"{flag}: unknown check ID(s) {', '.join(unknown)}; known: {', '.join(CHECKS)}"
        )
    return ids


def find_root(start: Path) -> Path:
    proc = scan_secrets.git_run(start, "rev-parse", "--show-toplevel")
    if proc is not None and proc.returncode == 0 and proc.stdout.strip():
        return Path(proc.stdout.decode().strip())
    return start


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Pre-commit / pre-push checks for a Python repo (ruff, type check, pytest, "
        "secrets, hygiene, README). Reports only; never fixes, commits or pushes. "
        "Exit 1 on any error.",
        epilog="check IDs: " + "; ".join(f"{k} {v}" for k, v in CHECK_TITLES.items()),
    )
    parser.add_argument("--root", type=Path, help="repo root (default: the git root of the cwd)")
    parser.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    parser.add_argument("--only", metavar="IDS", help="comma-separated check IDs to run")
    parser.add_argument("--skip", metavar="IDS", help="comma-separated check IDs to skip")
    parser.add_argument("--no-log", action="store_true", help="do not append to runs.log")
    parser.add_argument(
        "--log-file",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "runs.log",
        help="run log path (default: runs.log next to SKILL.md)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    only = parse_ids(args.only, parser, "--only")
    skip = parse_ids(args.skip, parser, "--skip")
    root = args.root.resolve() if args.root else find_root(Path.cwd())
    if not root.is_dir():
        print(f"repo-preflight: not a directory: {root}", file=sys.stderr)
        return 2
    selected = [c for c in CHECKS if (not only or c in only) and c not in skip]
    report = run_checks(root, selected)
    print(render_json(report) if args.json else render_markdown(report))
    if not args.no_log:
        append_run_log(args.log_file, report)
    return 1 if report.errors else 0


if __name__ == "__main__":
    sys.exit(main())
