"""Shared helpers for the job-tailor scripts (paths, safety checks, text reading)."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import NoReturn

ENV_PROFILE = "JOB_TAILOR_PROFILE"
ENV_OUT = "JOB_TAILOR_OUT"


def die(message: str) -> NoReturn:
    """Print an error to stderr and exit 2 (bad usage or unsafe path)."""
    print(f"error: {message}", file=sys.stderr)
    sys.exit(2)


def default_profile_path() -> Path:
    """$JOB_TAILOR_PROFILE, else ~/.config/job-tailor/profile.md."""
    env = os.environ.get(ENV_PROFILE)
    if env:
        return Path(env).expanduser()
    return Path.home() / ".config" / "job-tailor" / "profile.md"


def default_out_root() -> Path:
    """$JOB_TAILOR_OUT, else ~/Documents/job-applications."""
    env = os.environ.get(ENV_OUT)
    if env:
        return Path(env).expanduser()
    return Path.home() / "Documents" / "job-applications"


def find_git_root(path: Path) -> Path | None:
    """The nearest ancestor (or the path itself) holding a .git entry, if any."""
    start = path.expanduser().resolve()
    for candidate in (start, *start.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def refuse_in_repo(path: Path, what: str) -> None:
    """Exit 2 if `path` is inside a git checkout: personal data must never land in a repo."""
    root = find_git_root(path)
    if root is not None:
        die(f"{what} {path} is inside the git repository {root}; choose a folder outside it")


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "unknown"


def read_text(path: Path, what: str) -> str:
    try:
        return path.expanduser().read_text(encoding="utf-8")
    except OSError as exc:
        die(f"cannot read {what} {path}: {exc.strerror or exc}")


GAP_HEADING_RE = re.compile(r"^(#+)\s*(not in my background|gaps?)\b", re.IGNORECASE)


def drop_gap_sections(text: str) -> str:
    """Remove profile sections that list what the user does NOT have: naming Kafka there must
    not make Kafka count as 'in the profile'."""
    out: list[str] = []
    skip_level = 0
    for line in text.splitlines():
        heading = re.match(r"^(#+)\s", line)
        if heading and skip_level and len(heading.group(1)) <= skip_level:
            skip_level = 0
        gap = GAP_HEADING_RE.match(line)
        if gap:
            skip_level = len(gap.group(1))
        if not skip_level:
            out.append(line)
    return "\n".join(out)
