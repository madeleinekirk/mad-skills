#!/usr/bin/env python3
"""Test whether sample prompts would invoke a skill, using each skill's tests/triggers.yaml.

triggers.yaml has two lists of prompts: should_trigger and should_not_trigger. An entry is a
string, or a mapping {prompt: "...", flaky: true} for a prompt that triggers only some of the
time. A flaky prompt is run 3 times by default and judged by majority vote; other prompts run
once. An explicit --runs N applies to every prompt.

Two methods, always labelled in the report:

  tested  Each prompt is run through headless Claude Code:
            claude -p --output-format stream-json --verbose --max-turns 1
                   --plugin-dir <temp wrapper around the skill>
          and the stream is searched for a Skill tool call naming the skill. This costs API
          money (capped per call with --max-budget-usd) and is not deterministic.
  judged  No prompt is run. The script prints the skill's description and the prompts so
          that Claude (or you) can judge each one. Used with --mode judge, or automatically
          when `claude` is missing or the first headless run fails.

The script never edits a description. It only reports misses.

Exit codes: 0 every prompt behaved as expected (or judging was requested), 1 at least one
miss, 2 a headless run could not be completed or bad usage.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import yaml

PLUGIN_NAME = "skilltrial"  # skills in the wrapper plugin show up as "skilltrial:<skill>"
OK_RESULT_SUBTYPES = {"success", "error_max_turns", "error_max_budget_usd"}
DEFAULT_TIMEOUT = 120
DEFAULT_BUDGET = 0.50
FLAKY_RUNS = 3  # default runs for a prompt marked `flaky: true` (majority vote)


class TriggerFileError(Exception):
    """tests/triggers.yaml is missing or malformed."""


# ---------------------------------------------------------------------------------------
# triggers.yaml and skill metadata
# ---------------------------------------------------------------------------------------


@dataclass
class Triggers:
    should_trigger: list[str]
    should_not_trigger: list[str]
    flaky: set[str] = field(default_factory=set)  # prompts marked `flaky: true`

    def cases(self) -> list[tuple[str, bool]]:
        return [(p, True) for p in self.should_trigger] + [
            (p, False) for p in self.should_not_trigger
        ]


def _parse_item(path: Path, key: str, item: object) -> tuple[str, bool]:
    """A prompt entry: a non-empty string, or {prompt: str, flaky: bool}."""
    if isinstance(item, str) and item.strip():
        return item, False
    if isinstance(item, dict) and set(item) <= {"prompt", "flaky"}:
        prompt, flaky = item.get("prompt"), item.get("flaky", False)
        if isinstance(prompt, str) and prompt.strip() and isinstance(flaky, bool):
            return prompt, flaky
    raise TriggerFileError(
        f"{path}: '{key}' must be a list of non-empty strings or {{prompt, flaky}} mappings"
    )


def load_triggers(path: Path) -> Triggers:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise TriggerFileError(f"{path}: {exc}") from exc
    if not isinstance(data, dict):
        raise TriggerFileError(f"{path}: expected a mapping with should_trigger/should_not_trigger")
    unknown = set(data) - {"should_trigger", "should_not_trigger"}
    if unknown:
        raise TriggerFileError(f"{path}: unknown keys {sorted(unknown)}")
    lists: dict[str, list[str]] = {}
    flaky: set[str] = set()
    for key in ("should_trigger", "should_not_trigger"):
        value = data.get(key) or []
        if not isinstance(value, list):
            raise TriggerFileError(f"{path}: '{key}' must be a list")
        lists[key] = []
        for item in value:
            prompt, is_flaky = _parse_item(path, key, item)
            lists[key].append(prompt)
            if is_flaky:
                flaky.add(prompt)
    if not lists["should_trigger"] and not lists["should_not_trigger"]:
        raise TriggerFileError(f"{path}: no prompts listed")
    return Triggers(**lists, flaky=flaky)


def read_description(skill_dir: Path) -> str:
    try:
        text = (skill_dir / "SKILL.md").read_text(encoding="utf-8").replace("\r\n", "\n")
        if not text.startswith("---\n"):
            return ""
        end = text.find("\n---", 4)
        data = yaml.safe_load(text[4:end]) if end != -1 else None
    except (OSError, yaml.YAMLError):
        return ""
    desc = data.get("description") if isinstance(data, dict) else ""
    return " ".join(str(desc or "").split())


def find_root(start: Path) -> Path | None:
    for candidate in (start, *start.parents):
        if (candidate / "skills").is_dir():
            return candidate
    fallback = Path(__file__).resolve().parents[3]
    return fallback if (fallback / "skills").is_dir() else None


# ---------------------------------------------------------------------------------------
# Reading `claude -p --output-format stream-json --verbose` output
# ---------------------------------------------------------------------------------------


@dataclass
class StreamResult:
    loaded: list[str] | None = None  # skills listed in the init event, if present
    invoked: list[str] = field(default_factory=list)  # top-level Skill tool calls, in order
    saw_assistant: bool = False
    result_subtype: str = ""
    cost_usd: float = 0.0
    error: str = ""  # non-empty when the run says nothing about triggering


def skill_matches(invoked: str, skill: str) -> bool:
    """A plugin skill is reported as '<plugin>:<skill>'; a personal skill as '<skill>'."""
    return invoked == skill or invoked.endswith(f":{skill}")


def parse_stream(text: str) -> StreamResult:
    """Parse stream-json lines. Non-JSON lines are ignored.

    The real event shape (captured from Claude Code 2.1.340, see tests/fixtures) is an
    assistant event whose content has a block
      {"type": "tool_use", "name": "Skill", "input": {"skill": "<plugin>:<skill>"}}
    Run with --max-turns 1, claude still emits that block but exits non-zero with result
    subtype error_max_turns, so the exit code and is_error are not failure signals.
    """
    res = StreamResult()
    result_event: dict | None = None
    for line in text.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            skills = event.get("skills")
            res.loaded = [str(s) for s in skills] if isinstance(skills, list) else None
        elif kind == "assistant" and event.get("parent_tool_use_id") is None:
            res.saw_assistant = True
            content = event.get("message", {}).get("content", [])
            for block in content if isinstance(content, list) else []:
                if not isinstance(block, dict) or block.get("type") != "tool_use":
                    continue
                if block.get("name") == "Skill":
                    inp = block.get("input") or {}
                    name = inp.get("skill") or inp.get("name")
                    if isinstance(name, str):
                        res.invoked.append(name)
        elif kind == "result":
            result_event = event
    if result_event is not None:
        res.result_subtype = str(result_event.get("subtype", ""))
        res.cost_usd = float(result_event.get("total_cost_usd") or 0.0)
        if result_event.get("is_error") and res.result_subtype not in OK_RESULT_SUBTYPES:
            detail = result_event.get("result") or "; ".join(result_event.get("errors") or [])
            res.error = f"claude reported {res.result_subtype or 'an error'}: {detail}".strip()
    if not res.error and not res.saw_assistant:
        res.error = "claude produced no assistant message"
    return res


# ---------------------------------------------------------------------------------------
# Running headless Claude Code
# ---------------------------------------------------------------------------------------


@dataclass
class RunSettings:
    claude_bin: str
    wrapper: Path
    cwd: Path
    timeout: int
    budget: float
    model: str = ""


def make_wrapper(skill_dir: Path, parent: Path) -> Path:
    """A throwaway plugin with only this skill. Other repo skills are left out; skills that are
    already installed in Claude Code still load and can compete."""
    wrapper = parent / f"wrap-{skill_dir.name}"
    (wrapper / ".claude-plugin").mkdir(parents=True)
    (wrapper / "skills").mkdir()
    manifest = {"name": PLUGIN_NAME, "version": "0.0.0", "description": "skill-check trial"}
    (wrapper / ".claude-plugin" / "plugin.json").write_text(json.dumps(manifest))
    target = wrapper / "skills" / skill_dir.name
    try:
        target.symlink_to(skill_dir.resolve(), target_is_directory=True)
    except OSError:
        shutil.copytree(skill_dir, target, ignore=shutil.ignore_patterns("__pycache__", "runs.log"))
    return wrapper


def run_headless(prompt: str, settings: RunSettings) -> StreamResult:
    cmd = [
        settings.claude_bin,
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--max-turns",
        "1",
        "--no-session-persistence",
        "--plugin-dir",
        str(settings.wrapper),
        "--max-budget-usd",
        str(settings.budget),
    ]
    if settings.model:
        cmd += ["--model", settings.model]
    try:
        proc = subprocess.run(
            cmd,
            input=prompt,  # on stdin so a prompt that starts with '-' is not read as a flag
            capture_output=True,
            text=True,
            timeout=settings.timeout,
            cwd=settings.cwd,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return StreamResult(error=f"timed out after {settings.timeout}s")
    except OSError as exc:
        return StreamResult(error=f"could not run {settings.claude_bin}: {exc}")
    result = parse_stream(proc.stdout)
    if result.error and proc.stderr.strip():
        tail = proc.stderr.strip().splitlines()[-1]
        result.error += f" (stderr: {tail})"
    return result


# ---------------------------------------------------------------------------------------
# Evaluating a skill
# ---------------------------------------------------------------------------------------


@dataclass
class PromptOutcome:
    prompt: str
    expect_trigger: bool
    method: str  # "tested" or "judged"
    triggered: int = 0
    runs: int = 0
    competing: list[str] = field(default_factory=list)
    error: str = ""
    cost_usd: float = 0.0
    flaky: bool = False  # marked `flaky: true`; judged by majority vote over several runs

    @property
    def did_trigger(self) -> bool:
        return self.runs > 0 and self.triggered * 2 > self.runs

    @property
    def status(self) -> str:
        if self.method == "judged":
            return "pending"
        if self.error:
            return "error"
        return "ok" if self.did_trigger == self.expect_trigger else "miss"


@dataclass
class SkillOutcome:
    name: str
    description: str
    method: str
    outcomes: list[PromptOutcome] = field(default_factory=list)
    note: str = ""

    def count(self, status: str) -> int:
        return sum(1 for o in self.outcomes if o.status == status)


def probe_prompt(
    prompt: str, expect: bool, skill: str, settings: RunSettings, runs: int, flaky: bool = False
) -> PromptOutcome:
    out = PromptOutcome(prompt, expect, "tested", flaky=flaky)
    for _ in range(runs):
        res = run_headless(prompt, settings)
        out.cost_usd += res.cost_usd
        not_loaded = res.loaded is not None and not any(skill_matches(s, skill) for s in res.loaded)
        if not res.error and not_loaded:
            res.error = f"skill '{skill}' was not loaded by claude; run lint_skills.py"
        if res.error:
            out.error = res.error
            return out
        out.runs += 1
        if any(skill_matches(s, skill) for s in res.invoked):
            out.triggered += 1
        else:
            out.competing += [s for s in res.invoked if s not in out.competing]
    return out


def evaluate_skill(
    name: str,
    skill_dir: Path,
    triggers: Triggers,
    mode: str,
    make_settings: Callable[[Path], RunSettings],
    runs: int | None,
) -> SkillOutcome:
    description = read_description(skill_dir)
    if mode == "judge":
        outcome = SkillOutcome(name, description, "judged")
        outcome.outcomes = [
            PromptOutcome(p, e, "judged", flaky=p in triggers.flaky) for p, e in triggers.cases()
        ]
        return outcome
    outcome = SkillOutcome(name, description, "tested")
    settings = make_settings(skill_dir)
    for prompt, expect in triggers.cases():
        flaky = prompt in triggers.flaky
        n = runs if runs is not None else (FLAKY_RUNS if flaky else 1)
        outcome.outcomes.append(probe_prompt(prompt, expect, name, settings, n, flaky))
        if outcome.outcomes[-1].error:
            break  # an error is almost always systematic (auth, network); stop spending
    return outcome


# ---------------------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------------------


def _cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def render_markdown(outcomes: list[SkillOutcome], skipped: list[str], notes: list[str]) -> str:
    out = ["# Trigger check", ""]
    out += [f"> {n}" for n in notes] + ([""] if notes else [])
    for skill in outcomes:
        if skill.method == "judged":
            out += [
                f"## {skill.name} — judged (verdicts pending)",
                "",
                f"Description: {skill.description or '_none_'}",
                "",
                "Judge each prompt: would Claude invoke this skill from its description alone? "
                'Label every result **judged**, never "tested".',
                "",
                "| # | Prompt | Should trigger | Verdict (judged) |",
                "|---|---|---|---|",
            ]
            for i, o in enumerate(skill.outcomes, 1):
                expect = "yes" if o.expect_trigger else "no"
                out.append(f"| {i} | {_cell(o.prompt)} | {expect} | _pending_ |")
            out.append("")
            continue
        misses = [o for o in skill.outcomes if o.status == "miss"]
        errors = [o for o in skill.outcomes if o.status == "error"]
        verdict = "PASS" if not misses and not errors else ("ERROR" if errors else "FAIL")
        out += [
            f"## {skill.name} — {verdict} (tested)",
            "",
            f"{skill.count('ok')}/{len(skill.outcomes)} prompts behaved as expected, "
            f"{len(misses)} miss(es), {len(errors)} error(s).",
            "",
            "| # | Prompt | Should trigger | Triggered | Result |",
            "|---|---|---|---|---|",
        ]
        for i, o in enumerate(skill.outcomes, 1):
            label = _cell(o.prompt) + (" _(flaky)_" if o.flaky else "")
            if o.error:
                out.append(
                    f"| {i} | {label} | {'yes' if o.expect_trigger else 'no'} | - | "
                    f"error: {_cell(o.error)} |"
                )
                continue
            extra = (
                f" (instead: {', '.join(o.competing)})"
                if o.competing and o.status == "miss"
                else ""
            )
            out.append(
                f"| {i} | {label} | {'yes' if o.expect_trigger else 'no'} | "
                f"{o.triggered}/{o.runs} | {o.status}{extra} |"
            )
        out.append("")
        if any(o.flaky for o in skill.outcomes):
            out += [
                f"_(flaky)_ prompts are judged by majority vote over {FLAKY_RUNS} runs "
                "(unless --runs was given); the Triggered column shows the count.",
                "",
            ]
        if misses:
            out += [
                "**Misses.** Propose a better description to the user as a diff and wait for "
                "approval. Do not edit the description.",
                "",
                f"Current description: {skill.description or '_none_'}",
                "",
            ]
            for o in misses:
                want = "should have triggered" if o.expect_trigger else "should not have triggered"
                out.append(f"- `{_cell(o.prompt)}` {want}.")
            out.append("")
        cost = sum(o.cost_usd for o in skill.outcomes)
        out += [f"Cost: about ${cost:.2f} (client-side estimate).", ""]
    if skipped:
        out += ["## Skipped", ""] + [f"- {s}" for s in skipped] + [""]
    return "\n".join(out).rstrip() + "\n"


def to_json(outcomes: list[SkillOutcome], skipped: list[str], notes: list[str]) -> str:
    return json.dumps(
        {
            "notes": notes,
            "skipped": skipped,
            "skills": [
                {
                    "name": s.name,
                    "method": s.method,
                    "description": s.description,
                    "prompts": [
                        {
                            "prompt": o.prompt,
                            "should_trigger": o.expect_trigger,
                            "method": o.method,
                            "status": o.status,
                            "triggered": o.triggered,
                            "runs": o.runs,
                            "flaky": o.flaky,
                            "competing": o.competing,
                            "error": o.error,
                        }
                        for o in s.outcomes
                    ],
                }
                for s in outcomes
            ],
        },
        indent=2,
    )


# ---------------------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Test whether prompts in tests/triggers.yaml would invoke each skill.",
    )
    parser.add_argument(
        "--root", type=Path, help="repo root (default: nearest parent with skills/)"
    )
    parser.add_argument(
        "--skill", action="append", metavar="NAME", help="skill to check (repeatable)"
    )
    parser.add_argument(
        "--mode",
        choices=["auto", "headless", "judge"],
        default="auto",
        help="auto: headless if claude works, else judge; headless: require it; judge: never run",
    )
    parser.add_argument(
        "--runs",
        type=int,
        default=None,
        help=f"runs per prompt, majority vote (default: 1, or {FLAKY_RUNS} for a prompt marked "
        "flaky: true in triggers.yaml)",
    )
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="seconds per run")
    parser.add_argument(
        "--max-budget-usd",
        type=float,
        default=DEFAULT_BUDGET,
        help=f"spend cap per run (default {DEFAULT_BUDGET})",
    )
    parser.add_argument("--model", default="", help="model alias or name passed to claude")
    parser.add_argument(
        "--claude-bin", default="claude", help="claude executable (default: claude)"
    )
    parser.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.runs is not None and args.runs < 1:
        parser.error("--runs must be at least 1")
    root = args.root.resolve() if args.root else find_root(Path.cwd())
    if root is None or not (root / "skills").is_dir():
        print("check_triggers: no skills/ folder found; pass --root", file=sys.stderr)
        return 2
    all_dirs = sorted(
        p for p in (root / "skills").iterdir() if p.is_dir() and not p.name.startswith((".", "__"))
    )
    names = [d.name for d in all_dirs]
    unknown = [s for s in args.skill or [] if s not in names]
    if unknown:
        print(f"check_triggers: no such skill: {', '.join(unknown)}", file=sys.stderr)
        return 2
    targets = [d for d in all_dirs if not args.skill or d.name in args.skill]

    jobs: list[tuple[Path, Triggers]] = []
    skipped: list[str] = []
    for skill_dir in targets:
        path = skill_dir / "tests" / "triggers.yaml"
        if not path.is_file():
            skipped.append(f"{skill_dir.name}: no tests/triggers.yaml")
            continue
        try:
            jobs.append((skill_dir, load_triggers(path)))
        except TriggerFileError as exc:
            print(f"check_triggers: {exc}", file=sys.stderr)
            return 2

    notes: list[str] = []
    mode = args.mode
    claude_path = shutil.which(args.claude_bin)
    if mode in ("auto", "headless") and claude_path is None:
        if mode == "headless":
            print(f"check_triggers: '{args.claude_bin}' not found on PATH", file=sys.stderr)
            return 2
        notes.append(f"`{args.claude_bin}` not found, so prompts are **judged**, not tested.")
        mode = "judge"

    outcomes: list[SkillOutcome] = []
    with tempfile.TemporaryDirectory(prefix="skill-check-") as tmp:
        tmp_path = Path(tmp)
        (tmp_path / "cwd").mkdir()

        def make_settings(skill_dir: Path) -> RunSettings:
            return RunSettings(
                claude_bin=claude_path or args.claude_bin,
                wrapper=make_wrapper(skill_dir, tmp_path),
                cwd=tmp_path / "cwd",
                timeout=args.timeout,
                budget=args.max_budget_usd,
                model=args.model,
            )

        for index, (skill_dir, triggers) in enumerate(jobs):
            current = mode
            outcome = evaluate_skill(
                skill_dir.name, skill_dir, triggers, current, make_settings, args.runs
            )
            first_error = outcome.outcomes[0].error if outcome.outcomes else ""
            if mode == "auto" and index == 0 and first_error:
                # The very first headless run failed: claude is unusable here (not logged in,
                # no network, ...). Judge everything instead and say why.
                notes.append(
                    f"Headless run failed ({first_error}), so prompts are **judged**, not tested."
                )
                mode = "judge"
                outcome = evaluate_skill(
                    skill_dir.name, skill_dir, triggers, "judge", make_settings, args.runs
                )
            outcomes.append(outcome)

    if mode == "judge" and not notes:
        notes.append("Judge mode: no prompts were run. Results must be labelled **judged**.")
    print(
        to_json(outcomes, skipped, notes)
        if args.json
        else render_markdown(outcomes, skipped, notes)
    )
    if any(o.count("error") for o in outcomes):
        return 2
    return 1 if any(o.count("miss") for o in outcomes) else 0


if __name__ == "__main__":
    sys.exit(main())
