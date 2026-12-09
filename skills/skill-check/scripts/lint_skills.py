#!/usr/bin/env python3
"""Lint every skills/*/SKILL.md in a repo against the Agent Skills rules and repo conventions.

Static checks only (nothing is sent anywhere). Each finding has a stable ID (SC001...) that
references/rules.md explains. Findings are errors, warnings or info notes; only errors make
the run fail.

By default the repo root is the nearest parent of the current directory that has a skills/
folder, falling back to the repo this script lives in. Every run appends one line to
runs.log next to SKILL.md (use --no-log to skip).

Exit codes: 0 no errors (warnings are fine), 1 at least one error, 2 bad usage.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import yaml

DEFAULT_MAX_LINES = 500
NAME_MAX = 64
DESCRIPTION_MAX = 1024
LISTING_MAX = 1536  # Claude Code truncates description + when_to_use at this length
COMPATIBILITY_MAX = 500
TOC_MIN_LINES = 100  # reference files longer than this need a table of contents
HELP_TIMEOUT_SECONDS = 10

ERROR, WARNING, INFO = "error", "warning", "info"
SEVERITY_ORDER = {ERROR: 0, WARNING: 1, INFO: 2}

CHECKS: dict[str, str] = {
    "SC001": "SKILL.md exists and its frontmatter parses",
    "SC002": "name is present and valid",
    "SC003": "name matches the folder name",
    "SC004": "description is present and valid",
    "SC005": "description fits the skill listing cap",
    "SC006": "description says what the skill does and when to use it",
    "SC007": "description is written in the third person",
    "SC008": "frontmatter keys are portable",
    "SC009": "body is within the line limit",
    "SC010": "every referenced path exists",
    "SC011": "no files in the folder go unreferenced",
    "SC012": "has a Gotchas section",
    "SC013": "scripts have a shebang or run with python",
    "SC014": "scripts answer --help",
    "SC015": "listed in marketplace.json",
    "SC016": "listed in the README skills table",
    "SC017": "no imports from sibling skill folders",
    "SC018": "long reference files have a table of contents",
}
REPO_CHECKS: dict[str, str] = {
    "SC100": "marketplace.json is valid",
    "SC101": "every marketplace entry has a skill folder",
}

# Keys the Agent Skills format allows. claude.ai uploads and the Skills API reject any other.
PORTABLE_KEYS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
# Keys Claude Code supports on top of that (see the Claude Code skills docs).
CLAUDE_CODE_KEYS = {
    "when_to_use", "argument-hint", "arguments", "disable-model-invocation", "user-invocable",
    "disallowed-tools", "model", "effort", "context", "agent", "background", "hooks", "paths",
    "shell",
}  # fmt: skip

# Cue phrases for the "when to use" half of a description. A bare "if" is deliberately not a
# cue: it matches far too much ordinary prose.
WHEN_CUES = [
    r"\buse (?:this |the |it )?(?:skill )?(?:when|whenever|for|before|after)\b",
    r"\bused (?:when|whenever|for|before|after)\b",
    r"\bshould be used\b",
    r"\bwhen (?:the |a )?(?:user|you|asked|asking|someone|they|working)\b",
    r"\bwhenever\b",
    r"\btrigger(?:s|ed|ing)?\b",
    r"\b(?:user|they) (?:asks?|wants?|says?|mentions?|requests?)\b",
]
WHEN_RE = re.compile("|".join(WHEN_CUES), re.IGNORECASE)
WHAT_MIN_WORDS = 4
PERSON_RE = re.compile(r"\b(?:I|I'm|I'll|I've)\b|\b(?:we|you|your|yours)\b", re.IGNORECASE)
XML_TAG_RE = re.compile(r"</?[A-Za-z][^>]*>")
REF_CHARS = r"[\w./*<>{}\[\]$%-]*"
LINK_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
BACKSLASH_REF_RE = re.compile(r"\b(?:scripts|references|assets)\\[\w.]")
TEXT_SUFFIXES = {
    ".md", ".py", ".sh", ".txt", ".yaml", ".yml", ".json", ".toml", ".cfg", ".ini", ".js", ".ts",
}  # fmt: skip
EXEMPT_FILES = {"README.md", "LICENSE", "LICENSE.md", "LICENSE.txt", "runs.log", "SKILL.md"}
RESERVED_WORDS = ("anthropic", "claude")


@dataclass
class Finding:
    id: str
    severity: str
    message: str
    fix: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"id": self.id, "severity": self.severity, "message": self.message, "fix": self.fix}


@dataclass
class SkillResult:
    name: str
    findings: list[Finding] = field(default_factory=list)
    passes: list[str] = field(default_factory=list)  # check IDs that ran clean
    skipped: set[str] = field(default_factory=set)  # check IDs that could not run

    def count(self, severity: str) -> int:
        return sum(1 for f in self.findings if f.severity == severity)

    @property
    def status(self) -> str:
        return "FAIL" if self.count(ERROR) else "PASS"

    def add(self, check_id: str, severity: str, message: str, fix: str = "") -> None:
        self.findings.append(Finding(check_id, severity, message, fix))

    def finish(self) -> None:
        seen = {f.id for f in self.findings}
        self.passes = [c for c in CHECKS if c not in seen and c not in self.skipped]
        self.findings.sort(key=lambda f: (SEVERITY_ORDER[f.severity], f.id))


@dataclass
class Marketplace:
    path: Path
    plugins: list[dict] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    loaded: bool = False


@dataclass
class Report:
    root: Path
    max_lines: int
    skills: list[SkillResult]
    repo_findings: list[Finding]
    repo_passes: list[str]
    when: str

    def total(self, severity: str) -> int:
        return sum(s.count(severity) for s in self.skills) + sum(
            1 for f in self.repo_findings if f.severity == severity
        )

    @property
    def overall(self) -> str:
        return "FAIL" if self.total(ERROR) else "PASS"


# ---------------------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------------------


def split_frontmatter(text: str) -> tuple[dict | None, str, str]:
    """Return (frontmatter, body, error). frontmatter is None when it cannot be parsed."""
    text = text.lstrip("﻿").replace("\r\n", "\n")
    if not text.startswith("---\n"):
        return None, text, "SKILL.md must start with a line containing only '---'"
    closing = re.search(r"^---[ \t]*$", text[4:], re.MULTILINE)
    if closing is None:
        return None, text, "frontmatter is never closed with a line containing only '---'"
    raw = text[4 : 4 + closing.start()]
    body = text[4 + closing.end() :].lstrip("\n")
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        problem = str(exc).replace("\n", " ")
        return None, body, f"frontmatter is not valid YAML: {problem}"
    if data is None:
        return {}, body, ""
    if not isinstance(data, dict):
        return None, body, "frontmatter must be a YAML mapping of keys to values"
    return {str(k): v for k, v in data.items()}, body, ""


def find_root(start: Path) -> Path | None:
    for candidate in (start, *start.parents):
        if (candidate / "skills").is_dir():
            return candidate
    fallback = Path(__file__).resolve().parents[3]
    return fallback if (fallback / "skills").is_dir() else None


def normalize_source(value: object) -> str:
    return str(value).strip().removeprefix("./").rstrip("/")


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


# ---------------------------------------------------------------------------------------
# Repo-level inputs: marketplace.json and README.md
# ---------------------------------------------------------------------------------------


def load_marketplace(root: Path) -> Marketplace:
    path = root / ".claude-plugin" / "marketplace.json"
    mp = Marketplace(path=path)

    def err(message: str, fix: str = "") -> None:
        mp.findings.append(Finding("SC100", ERROR, message, fix))

    if not path.is_file():
        err(
            ".claude-plugin/marketplace.json not found",
            "Create it with name, owner and one plugins[] entry per skill.",
        )
        return mp
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        err(f"marketplace.json is not valid JSON: {exc}")
        return mp
    if not isinstance(data, dict):
        err("marketplace.json must be a JSON object")
        return mp
    mp.loaded = True
    if not isinstance(data.get("name"), str) or not data["name"]:
        err("marketplace.json is missing a string 'name'")
    owner = data.get("owner")
    if not isinstance(owner, dict) or not owner.get("name"):
        err("marketplace.json needs owner.name", 'Add "owner": {"name": "Your Name"}.')
    plugins = data.get("plugins")
    if not isinstance(plugins, list):
        err("marketplace.json needs a 'plugins' array")
        return mp
    seen: set[str] = set()
    for i, entry in enumerate(plugins):
        if not isinstance(entry, dict):
            err(f"plugins[{i}] is not an object")
            continue
        name = entry.get("name")
        if not isinstance(name, str) or not name:
            err(f"plugins[{i}] has no 'name'")
            continue
        mp.plugins.append(entry)
        if name in seen:
            err(f"plugin name '{name}' appears more than once")
        seen.add(name)
        if name.startswith(("claude-", "anthropic-")) or name in ("claude", "anthropic"):
            err(
                f"plugin name '{name}' is reserved (claude- / anthropic- prefixes fail "
                "`claude plugin validate`)",
                "Rename the skill and its folder.",
            )
        source = entry.get("source")
        if source is None:
            err(f"plugin '{name}' has no 'source'")
        elif isinstance(source, str):
            if not source.startswith("./"):
                err(f"plugin '{name}': source '{source}' must start with './'")
            if ".." in source.split("/"):
                err(f"plugin '{name}': source '{source}' must not contain '..'")
    return mp


def readme_rows(root: Path) -> list[str] | None:
    path = root / "README.md"
    if not path.is_file():
        return None
    return [ln for ln in read_text(path).splitlines() if ln.lstrip().startswith("|")]


# ---------------------------------------------------------------------------------------
# Per-skill checks
# ---------------------------------------------------------------------------------------


def check_name(result: SkillResult, fm: dict, folder: str) -> None:
    name = fm.get("name")
    if name is None:
        result.add(
            "SC002",
            ERROR,
            "frontmatter has no 'name'",
            "Add name: <folder name>. Claude Code defaults to the folder name, but the Agent "
            "Skills format and claude.ai uploads require it.",
        )
        result.skipped.add("SC003")
        return
    if not isinstance(name, str):
        result.add("SC002", ERROR, f"name must be a string, got {type(name).__name__}")
        result.skipped.add("SC003")
        return
    if len(name) > NAME_MAX:
        result.add("SC002", ERROR, f"name is {len(name)} characters (max {NAME_MAX})")
    if not re.fullmatch(r"[a-z0-9-]+", name):
        result.add(
            "SC002",
            ERROR,
            f"name '{name}' may only contain lowercase letters, digits and hyphens",
            "Rename to kebab-case, for example 'my-skill'.",
        )
    for word in RESERVED_WORDS:
        if word in name:
            result.add("SC002", ERROR, f"name '{name}' contains the reserved word '{word}'")
    if name.startswith("-") or name.endswith("-") or "--" in name:
        result.add(
            "SC002",
            WARNING,
            f"name '{name}' starts or ends with a hyphen or has consecutive hyphens",
            "The Agent Skills spec disallows these; use single hyphens between words.",
        )
    if name != folder:
        result.add(
            "SC003",
            ERROR,
            f"name '{name}' does not match the folder name '{folder}'",
            "Rename the folder or the name field so they are identical.",
        )
    if folder == "synced":
        result.add(
            "SC003",
            ERROR,
            "'synced' is reserved by Claude Code (synced claude.ai skills live there)",
            "Rename the folder.",
        )


def split_description(desc: str) -> tuple[str, bool]:
    """Return (the part before the first when-cue, whether any when-cue exists)."""
    match = WHEN_RE.search(desc)
    return (desc[: match.start()] if match else desc), match is not None


def check_description(result: SkillResult, fm: dict) -> None:
    desc = fm.get("description")
    if desc is None or (isinstance(desc, str) and not desc.strip()):
        result.add(
            "SC004",
            ERROR,
            "frontmatter has no description (or it is empty)",
            "Say what the skill does and when to use it, in the third person.",
        )
        result.skipped.update({"SC005", "SC006", "SC007"})
        return
    if not isinstance(desc, str):
        result.add(
            "SC004",
            ERROR,
            f"description must be a string, got {type(desc).__name__}",
            "Quote the value, or use a folded block scalar (description: >-).",
        )
        result.skipped.update({"SC005", "SC006", "SC007"})
        return
    desc = desc.strip()
    if len(desc) > DESCRIPTION_MAX:
        result.add(
            "SC004",
            ERROR,
            f"description is {len(desc)} characters (max {DESCRIPTION_MAX})",
            "Cut it down. Details belong in the SKILL.md body.",
        )
    if XML_TAG_RE.search(desc):
        result.add("SC004", ERROR, "description contains an XML-style tag", "Remove the <tags>.")

    extra = fm.get("when_to_use")
    combined = len(desc) + (len(extra.strip()) if isinstance(extra, str) else 0)
    if combined > LISTING_MAX:
        result.add(
            "SC005",
            WARNING,
            f"description + when_to_use is {combined} characters; Claude Code truncates the "
            f"skill listing entry at {LISTING_MAX}",
            "Move the key trigger phrases to the front or shorten the text.",
        )

    what, has_when = split_description(desc)
    problems = []
    if not has_when:
        problems.append("no when-clause found")
    if len(what.split()) < WHAT_MIN_WORDS:
        problems.append("does not say what the skill does before the when-clause")
    if problems:
        result.add(
            "SC006",
            WARNING,
            "description heuristic: " + " and ".join(problems),
            'State what it does, then add "Use when ..." with the phrases users say. This '
            "check is a heuristic; ignore it if the description already says both.",
        )

    unquoted = re.sub(r"\"[^\"]*\"|'[^']*'|“[^”]*”", " ", desc)
    person = PERSON_RE.search(unquoted)
    if person:
        result.add(
            "SC007",
            WARNING,
            f"description uses first or second person ('{person.group(0)}')",
            'Write it in the third person: "Processes X. Use when the user ...".',
        )


def check_keys(result: SkillResult, fm: dict) -> None:
    code_only = sorted(k for k in fm if k in CLAUDE_CODE_KEYS)
    unknown = sorted(k for k in fm if k not in PORTABLE_KEYS and k not in CLAUDE_CODE_KEYS)
    if code_only:
        result.add(
            "SC008",
            INFO,
            f"Claude Code-only keys: {', '.join(code_only)}. Claude Code supports them, but "
            "claude.ai uploads and the Skills API reject any key outside "
            f"{{{', '.join(sorted(PORTABLE_KEYS))}}} with a hard error",
            "Fine for plugins and personal skills. Remove them before uploading to claude.ai.",
        )
    if unknown:
        result.add(
            "SC008",
            WARNING,
            f"unknown frontmatter keys: {', '.join(unknown)}. Claude Code ignores them and "
            "claude.ai uploads reject them",
            "Check for typos, or move custom data under 'metadata:'.",
        )
    compat = fm.get("compatibility")
    if isinstance(compat, str) and len(compat) > COMPATIBILITY_MAX:
        result.add(
            "SC008",
            WARNING,
            f"compatibility is {len(compat)} characters (max {COMPATIBILITY_MAX})",
        )


def check_body_length(result: SkillResult, body: str, max_lines: int) -> None:
    lines = len(body.strip("\n").splitlines())
    if lines > max_lines:
        result.add(
            "SC009",
            ERROR,
            f"SKILL.md body is {lines} lines (limit {max_lines})",
            "Move detail into references/ files that SKILL.md links to, one level deep.",
        )


def _skill_files(skill_dir: Path) -> list[str]:
    files = []
    for path in sorted(skill_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(skill_dir)
        if any(p.startswith(".") or p == "__pycache__" for p in rel.parts):
            continue
        if path.suffix == ".pyc" or rel.as_posix() in EXEMPT_FILES:
            continue
        files.append(rel.as_posix())
    return files


def _normalize_refs(text: str, skill_name: str) -> str:
    text = re.sub(r"\$\{?CLAUDE_(?:SKILL_DIR|PLUGIN_ROOT)\}?/", " ", text)
    return text.replace(f"skills/{skill_name}/", " ")


def find_mentions(body: str, skill_dir: Path, skill_name: str) -> list[str]:
    """Paths under scripts/, references/, assets/ or any top-level folder of the skill."""
    dirs = {"scripts", "references", "assets"}
    dirs |= {
        p.name for p in skill_dir.iterdir() if p.is_dir() and not p.name.startswith((".", "__"))
    }
    alternatives = "|".join(re.escape(d) for d in sorted(dirs, key=len, reverse=True))
    pattern = re.compile(rf"(?<![\w./~$@-])(?:\./)?((?:{alternatives})/{REF_CHARS})")
    found: list[str] = []
    for match in pattern.finditer(_normalize_refs(body, skill_name)):
        token = match.group(1).rstrip(".,;:)'\"`-")
        if re.search(r"[*<>{}\[\]$%]", token):
            continue
        if token not in found:
            found.append(token)
    return found


def check_references(result: SkillResult, body: str, skill_dir: Path, skill_name: str) -> list[str]:
    mentions = find_mentions(body, skill_dir, skill_name)
    missing = {token.rstrip("/") for token in mentions if not (skill_dir / token).exists()}
    for token in mentions:
        if token.rstrip("/") in missing:
            result.add(
                "SC010",
                ERROR,
                f"SKILL.md mentions '{token}' but it does not exist",
                "Create the file, fix the path, or remove the mention.",
            )
    for target in LINK_RE.findall(body):
        if re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:|#|/", target) or re.search(r"[<>{}$]", target):
            continue
        rel = re.split(r"[#?]", target)[0]
        if not rel or rel.removeprefix("./").rstrip("/") in missing:
            continue  # empty anchor, or already reported as a missing mention
        resolved = (skill_dir / rel).resolve()
        if not resolved.is_relative_to(skill_dir.resolve()):
            result.add(
                "SC010",
                WARNING,
                f"link '{target}' points outside the skill folder",
                "Skills are installed standalone; keep everything the skill needs inside it.",
            )
        elif not resolved.exists():
            result.add("SC010", ERROR, f"link target '{target}' does not exist")
    if BACKSLASH_REF_RE.search(body):
        result.add(
            "SC010",
            WARNING,
            "SKILL.md uses a Windows-style backslash path",
            "Use forward slashes (scripts/helper.py) so paths work on every OS.",
        )
    return mentions


def _mentions_file(text: str, rel: str) -> bool:
    name = Path(rel).name
    if rel in text or re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text):
        return True
    if rel.endswith(".py"):
        stem = re.escape(Path(rel).stem)
        return re.search(rf"^\s*(?:from|import)\s+{stem}\b", text, re.MULTILINE) is not None
    return False


def check_unreferenced(
    result: SkillResult, skill_dir: Path, mentions: list[str], body: str
) -> None:
    files = _skill_files(skill_dir)
    referenced: set[str] = set()
    for token in mentions:
        base = token.rstrip("/")
        referenced.update(f for f in files if f == base or f.startswith(base + "/"))
    # A file used by a referenced file (a helper module, a template) counts as referenced.
    changed = True
    while changed:
        changed = False
        for src in sorted(referenced):
            if Path(src).suffix not in TEXT_SUFFIXES:
                continue
            text = read_text(skill_dir / src)
            for candidate in files:
                if candidate not in referenced and _mentions_file(text, candidate):
                    referenced.add(candidate)
                    changed = True
    for rel in files:
        if rel not in referenced:
            result.add(
                "SC011",
                WARNING,
                f"'{rel}' is not referenced from SKILL.md (directly or via a referenced file)",
                "Link to it from SKILL.md with a line saying when to read or run it, or delete it.",
            )


def check_gotchas(result: SkillResult, body: str) -> None:
    if not re.search(r"^#{1,6}\s*gotchas?\b", body, re.IGNORECASE | re.MULTILINE):
        result.add(
            "SC012",
            WARNING,
            'no "Gotchas" section',
            "Add a '## Gotchas' list of the mistakes Claude is most likely to make here.",
        )


def check_scripts(result: SkillResult, skill_dir: Path, run_scripts: bool) -> None:
    scripts_dir = skill_dir / "scripts"
    if not scripts_dir.is_dir():
        result.skipped.update({"SC013", "SC014"})
        return
    scripts = sorted(p for p in scripts_dir.rglob("*") if p.is_file() and p.suffix != ".pyc")
    scripts = [p for p in scripts if "__pycache__" not in p.parts]
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    for script in scripts:
        rel = script.relative_to(skill_dir).as_posix()
        text = read_text(script)
        has_shebang = text.startswith("#!")
        is_python = script.suffix == ".py"
        if is_python:
            try:
                ast.parse(text)
            except SyntaxError as exc:
                result.add(
                    "SC013", ERROR, f"{rel} has a syntax error: {exc.msg} (line {exc.lineno})"
                )
                continue
            if not has_shebang and not script.name.startswith("_"):
                result.add(
                    "SC013",
                    INFO,
                    f"{rel} has no shebang; it only runs as `python {rel}`",
                    "Add '#!/usr/bin/env python3' if you want it directly executable.",
                )
        elif not has_shebang:
            result.add(
                "SC013",
                ERROR,
                f"{rel} has no shebang and is not a .py file, so nothing says how to run it",
                "Add a shebang line such as '#!/usr/bin/env bash'.",
            )
            continue
        if script.name.startswith("_") or not is_python:
            continue  # helper modules and non-Python scripts are not executed
        if not run_scripts:
            result.skipped.add("SC014")
            continue
        try:
            proc = subprocess.run(
                [sys.executable, str(script), "--help"],
                capture_output=True,
                text=True,
                timeout=HELP_TIMEOUT_SECONDS,
                stdin=subprocess.DEVNULL,
                cwd=skill_dir,
                env=env,
                check=False,
            )
        except subprocess.TimeoutExpired:
            result.add(
                "SC014",
                ERROR,
                f"{rel} --help did not finish within {HELP_TIMEOUT_SECONDS}s",
                "Parse arguments before doing any work, for example with argparse.",
            )
            continue
        if proc.returncode != 0 or not proc.stdout.strip():
            tail = (proc.stderr.strip().splitlines() or ["no output"])[-1]
            result.add(
                "SC014",
                ERROR,
                f"{rel} --help exited {proc.returncode} ({tail})",
                "Make --help print usage and exit 0, for example with argparse.",
            )


def check_marketplace(result: SkillResult, mp: Marketplace, name: str) -> None:
    if not mp.loaded:
        result.skipped.add("SC015")
        return
    entries = [p for p in mp.plugins if p.get("name") == name]
    if not entries:
        result.add(
            "SC015",
            ERROR,
            f"'{name}' is not listed in .claude-plugin/marketplace.json",
            f'Add {{"name": "{name}", "source": "./", "skills": ["./skills/{name}"], '
            '"description": "..."} to plugins[].',
        )
        return
    wanted = f"skills/{name}"
    for entry in entries:
        skills = entry.get("skills", [])
        skills = [skills] if isinstance(skills, str) else skills
        source = entry.get("source")
        by_source = isinstance(source, str) and normalize_source(source) == wanted
        by_skills = isinstance(skills, list) and wanted in [normalize_source(s) for s in skills]
        if not (by_source or by_skills):
            result.add(
                "SC015",
                ERROR,
                f"marketplace entry '{name}' does not point at {wanted} "
                f"(source={source!r}, skills={skills!r})",
                f'Use "source": "./skills/{name}", or "source": "./" with '
                f'"skills": ["./skills/{name}"].',
            )


def check_readme(result: SkillResult, rows: list[str] | None, name: str) -> None:
    if rows is None:
        result.add("SC016", ERROR, "README.md not found at the repo root")
        return
    token = re.compile(rf"(?<![\w-]){re.escape(name)}(?![\w-])")
    if not any(token.search(row) for row in rows):
        result.add(
            "SC016",
            ERROR,
            f"'{name}' does not appear in a README.md table row",
            f"Add a row such as | [`{name}`](skills/{name}/SKILL.md) | What it does |.",
        )


def check_siblings(result: SkillResult, skill_dir: Path, name: str, all_names: list[str]) -> None:
    siblings = [n for n in all_names if n != name]
    if not siblings:
        return
    normalized = {s.replace("-", "_"): s for s in siblings}
    for path in sorted(skill_dir.rglob("*")):
        if not path.is_file() or path.suffix not in {".py", ".md", ".sh"}:
            continue
        if any(p.startswith(".") or p == "__pycache__" for p in path.relative_to(skill_dir).parts):
            continue
        rel = path.relative_to(skill_dir).as_posix()
        text = read_text(path)
        if path.suffix == ".py":
            try:
                tree = ast.parse(text)
            except SyntaxError:
                tree = None
            for node in ast.walk(tree) if tree else []:
                modules: list[str] = []
                if isinstance(node, ast.Import):
                    modules = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    modules = [node.module]
                for module in modules:
                    top = module.split(".")[0]
                    if top in normalized:
                        result.add(
                            "SC017",
                            ERROR,
                            f"{rel} imports from sibling skill '{normalized[top]}'",
                            "Skills must be self-contained. Copy the code or share it through "
                            "a package.",
                        )
        for sibling in siblings:
            if re.search(rf"(?:\.\./|skills/){re.escape(sibling)}(?![\w-])", text):
                result.add(
                    "SC017",
                    ERROR,
                    f"{rel} reaches into sibling skill folder '{sibling}'",
                    "Skills must be self-contained; do not read another skill's files.",
                )


def check_reference_tocs(result: SkillResult, skill_dir: Path) -> None:
    refs = skill_dir / "references"
    if not refs.is_dir():
        result.skipped.add("SC018")
        return
    for path in sorted(refs.rglob("*.md")):
        lines = read_text(path).splitlines()
        if len(lines) <= TOC_MIN_LINES:
            continue
        head = "\n".join(lines[:40])
        has_toc = re.search(r"^#{1,6}\s*(?:table of )?contents\b", head, re.I | re.M) or (
            head.count("](#") >= 3
        )
        if not has_toc:
            rel = path.relative_to(skill_dir).as_posix()
            result.add(
                "SC018",
                WARNING,
                f"{rel} is {len(lines)} lines and has no table of contents",
                f"Add a Contents list at the top; files over {TOC_MIN_LINES} lines need one "
                "so partial reads still show the full scope.",
            )


def check_skill(
    skill_dir: Path,
    all_names: list[str],
    mp: Marketplace,
    readme: list[str] | None,
    max_lines: int,
    run_scripts: bool,
) -> SkillResult:
    name = skill_dir.name
    result = SkillResult(name=name)
    skill_md = skill_dir / "SKILL.md"
    # List the directory instead of calling skill_md.is_file(): on case-insensitive
    # filesystems (macOS APFS and Windows default) is_file() is True for "skill.md" too.
    entries = [p.name for p in skill_dir.iterdir()]
    if "SKILL.md" not in entries or not skill_md.is_file():
        near = [n for n in entries if n.lower() == "skill.md"]
        hint = f"Rename '{near[0]}' to SKILL.md (exact case)." if near else "Create SKILL.md."
        result.add("SC001", ERROR, "SKILL.md not found", hint)
        result.skipped.update(c for c in CHECKS if c != "SC001")
        result.finish()
        return result

    fm, body, problem = split_frontmatter(read_text(skill_md))
    check_marketplace(result, mp, name)
    check_readme(result, readme, name)
    check_siblings(result, skill_dir, name, all_names)
    if fm is None:
        result.add(
            "SC001",
            ERROR,
            problem,
            "Frontmatter goes on line 1 between '---' lines. Quote values that contain "
            "': ' or start with special characters, or use a folded scalar (>-).",
        )
        result.skipped.update({"SC002", "SC003", "SC004", "SC005", "SC006", "SC007", "SC008"})
    else:
        check_name(result, fm, name)
        check_description(result, fm)
        check_keys(result, fm)
    check_body_length(result, body, max_lines)
    mentions = check_references(result, body, skill_dir, name)
    check_unreferenced(result, skill_dir, mentions, body)
    check_gotchas(result, body)
    check_scripts(result, skill_dir, run_scripts)
    check_reference_tocs(result, skill_dir)
    result.finish()
    return result


# ---------------------------------------------------------------------------------------
# Running and reporting
# ---------------------------------------------------------------------------------------


def discover(root: Path) -> list[Path]:
    skills_dir = root / "skills"
    return sorted(
        p for p in skills_dir.iterdir() if p.is_dir() and not p.name.startswith((".", "__"))
    )


def run_lint(
    root: Path, only: list[str] | None, max_lines: int, run_scripts: bool = True
) -> Report:
    dirs = discover(root)
    all_names = [d.name for d in dirs]
    mp = load_marketplace(root)
    readme = readme_rows(root)
    selected = [d for d in dirs if not only or d.name in only]
    results = [check_skill(d, all_names, mp, readme, max_lines, run_scripts) for d in selected]

    repo_findings = list(mp.findings)
    if mp.loaded:
        for entry in mp.plugins:
            if entry.get("name") not in all_names:
                repo_findings.append(
                    Finding(
                        "SC101",
                        WARNING,
                        f"marketplace entry '{entry.get('name')}' has no folder under skills/",
                        "Remove the entry or add the skill.",
                    )
                )
    if not dirs:
        repo_findings.append(Finding("SC100", ERROR, "no skills found under skills/"))
    seen = {f.id for f in repo_findings}
    repo_passes = [c for c in REPO_CHECKS if c not in seen]
    repo_findings.sort(key=lambda f: (SEVERITY_ORDER[f.severity], f.id))
    when = datetime.now(UTC).strftime("%Y-%m-%d")
    return Report(root, max_lines, results, repo_findings, repo_passes, when)


def _finding_line(f: Finding) -> str:
    line = f"- **{f.id}** {f.message}"
    return f"{line}  \n  _Fix:_ {f.fix}" if f.fix else line


def render_markdown(report: Report) -> str:
    out = [
        "# skill-check report",
        "",
        f"Root: `{report.root}` · {len(report.skills)} skill(s) · body limit "
        f"{report.max_lines} lines · {report.when}",
        "",
        f"**Overall: {report.overall}** · {report.total(ERROR)} error(s), "
        f"{report.total(WARNING)} warning(s), {report.total(INFO)} info",
        "",
    ]
    out += ["## Repository", ""]
    for severity, label in ((ERROR, "Errors"), (WARNING, "Warnings")):
        items = [f for f in report.repo_findings if f.severity == severity]
        if items:
            out += [f"**{label}**", "", *map(_finding_line, items), ""]
    if report.repo_passes:
        out += ["**Passes**", "", *(f"- {c} {REPO_CHECKS[c]}" for c in report.repo_passes), ""]
    for res in report.skills:
        out += [
            f"## {res.name} — {res.status}",
            "",
            f"{res.count(ERROR)} error(s), {res.count(WARNING)} warning(s), {res.count(INFO)} info",
            "",
        ]
        for severity, label in ((ERROR, "Errors"), (WARNING, "Warnings"), (INFO, "Info")):
            items = [f for f in res.findings if f.severity == severity]
            if items:
                out += [f"**{label}**", "", *map(_finding_line, items), ""]
        if res.passes:
            out += ["**Passes**", "", *(f"- {c} {CHECKS[c]}" for c in res.passes), ""]
    return "\n".join(out).rstrip() + "\n"


def render_json(report: Report) -> str:
    payload = {
        "overall": report.overall,
        "root": str(report.root),
        "max_lines": report.max_lines,
        "summary": {
            "skills": len(report.skills),
            "errors": report.total(ERROR),
            "warnings": report.total(WARNING),
            "info": report.total(INFO),
        },
        "repository": {
            "findings": [f.to_dict() for f in report.repo_findings],
            "passes": [{"id": c, "title": REPO_CHECKS[c]} for c in report.repo_passes],
        },
        "skills": [
            {
                "name": r.name,
                "status": r.status,
                "findings": [f.to_dict() for f in r.findings],
                "passes": [{"id": c, "title": CHECKS[c]} for c in r.passes],
            }
            for r in report.skills
        ],
    }
    return json.dumps(payload, indent=2)


def append_run_log(log_file: Path, report: Report) -> None:
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    names = ",".join(r.name for r in report.skills) or "-"
    line = (
        f"{stamp} skills={names} errors={report.total(ERROR)} "
        f"warnings={report.total(WARNING)} result={report.overall}\n"
    )
    try:
        with log_file.open("a", encoding="utf-8") as handle:
            handle.write(line)
    except OSError as exc:
        print(f"skill-check: could not write {log_file}: {exc}", file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Lint skills/*/SKILL.md against the Agent Skills rules. Exit 1 on any error.",
    )
    parser.add_argument(
        "--root", type=Path, help="repo root (default: nearest parent with skills/)"
    )
    parser.add_argument(
        "--skill", action="append", metavar="NAME", help="check only this skill (repeatable)"
    )
    parser.add_argument(
        "--max-lines",
        type=int,
        default=DEFAULT_MAX_LINES,
        help=f"SKILL.md body line limit (default {DEFAULT_MAX_LINES})",
    )
    parser.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    parser.add_argument(
        "--no-exec",
        action="store_true",
        help="do not run scripts with --help (use for skills you do not trust)",
    )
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
    if args.max_lines < 1:
        parser.error("--max-lines must be at least 1")
    root = args.root.resolve() if args.root else find_root(Path.cwd())
    if root is None or not (root / "skills").is_dir():
        print("skill-check: no skills/ folder found; pass --root", file=sys.stderr)
        return 2
    available = [d.name for d in discover(root)]
    unknown = [s for s in args.skill or [] if s not in available]
    if unknown:
        print(
            f"skill-check: no such skill: {', '.join(unknown)}. Available: "
            f"{', '.join(available) or 'none'}",
            file=sys.stderr,
        )
        return 2
    report = run_lint(root, args.skill, args.max_lines, run_scripts=not args.no_exec)
    print(render_json(report) if args.json else render_markdown(report))
    if not args.no_log:
        append_run_log(args.log_file, report)
    return 1 if report.total(ERROR) else 0


if __name__ == "__main__":
    sys.exit(main())
