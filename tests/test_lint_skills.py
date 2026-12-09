"""Tests for skills/skill-check/scripts/lint_skills.py using throwaway fixture repos."""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "skills" / "skill-check" / "scripts" / "lint_skills.py"

_spec = importlib.util.spec_from_file_location("lint_skills", SCRIPT)
lint = importlib.util.module_from_spec(_spec)
sys.modules["lint_skills"] = lint
_spec.loader.exec_module(lint)

GOOD_DESC = (
    "Does the example thing for a repo: reads its input and writes a summary. "
    'Use when the user asks to "do the thing" or wants a summary of the input.'
)
GOOD_BODY = """# Good skill

Run `scripts/run.py --help` to see the options. Details are in
[the guide](references/guide.md).

## Gotchas

- Watch out for the usual thing.
"""
GOOD_SCRIPT = '''#!/usr/bin/env python3
"""Do the thing."""

import argparse


def main() -> None:
    parser = argparse.ArgumentParser(description="Do the thing.")
    parser.add_argument("--x")
    parser.parse_args()


if __name__ == "__main__":
    main()
'''


def skill_md(
    name: str | None = "good-skill",
    description: object = GOOD_DESC,
    body: str = GOOD_BODY,
    extra: str = "",
) -> str:
    lines = ["---"]
    if name is not None:
        lines.append(f"name: {name}")
    if description is not None:
        lines.append(f"description: {json.dumps(description)}")
    if extra:
        lines.append(extra)
    lines += ["---", "", body]
    return "\n".join(lines)


def valid_files(name: str) -> dict[str, str]:
    return {
        "SKILL.md": skill_md(name=name, body=GOOD_BODY.replace("Good skill", name)),
        "scripts/run.py": GOOD_SCRIPT,
        "references/guide.md": "# Guide\n\nShort.\n",
    }


def default_marketplace(names: list[str]) -> dict:
    plugins = []
    for i, name in enumerate(names):
        if i % 2 == 0:  # exercise both accepted entry forms
            plugins.append({"name": name, "source": "./", "skills": [f"./skills/{name}"]})
        else:
            plugins.append({"name": name, "source": f"./skills/{name}"})
    return {"name": "test-skills", "owner": {"name": "Tester"}, "plugins": plugins}


def default_readme(names: list[str]) -> str:
    rows = "\n".join(f"| [`{n}`](skills/{n}/SKILL.md) | Does {n}. |" for n in names)
    return f"# Repo\n\n| Skill | What |\n|---|---|\n{rows}\n"


def build_repo(
    root: Path,
    overrides: dict[str, str | None] | None = None,
    marketplace: object = "default",
    readme: str | None = "default",
    names: tuple[str, ...] = ("good-skill", "other-skill"),
) -> Path:
    """Create a repo with valid skills; `overrides` patch files of good-skill (None deletes)."""
    for name in names:
        files = valid_files(name)
        if name == "good-skill":
            for rel, content in (overrides or {}).items():
                if content is None:
                    files.pop(rel, None)
                else:
                    files[rel] = content
        for rel, content in files.items():
            path = root / "skills" / name / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
    (root / ".claude-plugin").mkdir()
    mp = root / ".claude-plugin" / "marketplace.json"
    if marketplace == "default":
        mp.write_text(json.dumps(default_marketplace(list(names))))
    elif isinstance(marketplace, str):
        mp.write_text(marketplace)
    elif marketplace is not None:
        mp.write_text(json.dumps(marketplace))
    if readme == "default":
        (root / "README.md").write_text(default_readme(list(names)))
    elif readme is not None:
        (root / "README.md").write_text(readme)
    return root


def run(root: Path, only: list[str] | None = None, max_lines: int = 500, scripts: bool = True):
    return lint.run_lint(root, only, max_lines, run_scripts=scripts)


def pairs(report, skill: str = "good-skill") -> set[tuple[str, str]]:
    result = next(s for s in report.skills if s.name == skill)
    return {(f.id, f.severity) for f in result.findings}


def repo_pairs(report) -> set[tuple[str, str]]:
    return {(f.id, f.severity) for f in report.repo_findings}


# ---------------------------------------------------------------------------------------
# The valid fixture and the real repo
# ---------------------------------------------------------------------------------------


def test_valid_skill_has_no_findings(tmp_path):
    report = run(build_repo(tmp_path))
    for result in report.skills:
        assert result.findings == [], [f.to_dict() for f in result.findings]
        assert result.status == "PASS"
        assert set(result.passes) == set(lint.CHECKS)
    assert report.repo_findings == []
    assert report.overall == "PASS"


def test_real_repo_has_no_errors():
    report = run(REPO_ROOT)
    errors = [
        (r.name, f.id, f.message)
        for r in report.skills
        for f in r.findings
        if f.severity == "error"
    ]
    errors += [f.to_dict() for f in report.repo_findings if f.severity == "error"]
    assert errors == []
    assert "skill-check" in {r.name for r in report.skills}


# ---------------------------------------------------------------------------------------
# One broken fixture per error type
# ---------------------------------------------------------------------------------------

LONG_DESC = "Does a thing. Use when the user asks. " + "x" * 1100
LONG_REF = "# Long\n\n" + "\n".join(f"line {i}" for i in range(150)) + "\n"

ERROR_CASES = [
    ("no frontmatter", {"SKILL.md": "# just markdown\n"}, "SC001"),
    ("unclosed frontmatter", {"SKILL.md": "---\nname: good-skill\n"}, "SC001"),
    (
        "invalid yaml",
        {"SKILL.md": "---\nname: good-skill\ndescription: Does a: thing\n---\nbody\n"},
        "SC001",
    ),
    ("frontmatter not a mapping", {"SKILL.md": "---\n- a\n- b\n---\nbody\n"}, "SC001"),
    ("SKILL.md missing", {"SKILL.md": None}, "SC001"),
    ("wrong case filename", {"SKILL.md": None, "skill.md": skill_md()}, "SC001"),
    ("missing name", {"SKILL.md": skill_md(name=None)}, "SC002"),
    ("uppercase name", {"SKILL.md": skill_md(name="Good_Skill")}, "SC002"),
    ("name too long", {"SKILL.md": skill_md(name="a" * 65)}, "SC002"),
    ("reserved word in name", {"SKILL.md": skill_md(name="claude-helper")}, "SC002"),
    ("name not a string", {"SKILL.md": skill_md(name="123")}, "SC002"),
    ("name differs from folder", {"SKILL.md": skill_md(name="other-name")}, "SC003"),
    ("missing description", {"SKILL.md": skill_md(description=None)}, "SC004"),
    ("empty description", {"SKILL.md": skill_md(description="   ")}, "SC004"),
    ("description too long", {"SKILL.md": skill_md(description=LONG_DESC)}, "SC004"),
    (
        "description has xml tag",
        {"SKILL.md": skill_md(description="Does <b>things</b>. Use when the user asks.")},
        "SC004",
    ),
    ("description not a string", {"SKILL.md": skill_md(description=123)}, "SC004"),
    ("body over the limit", {"SKILL.md": skill_md(body=GOOD_BODY + "line\n" * 60)}, "SC009"),
    (
        "missing referenced file",
        {"SKILL.md": skill_md(body=GOOD_BODY + "\nSee `references/missing.md`.\n")},
        "SC010",
    ),
    (
        "missing link target",
        {"SKILL.md": skill_md(body=GOOD_BODY + "\nSee [x](docs/nope.md).\n")},
        "SC010",
    ),
    ("shell script without shebang", {"scripts/tool.sh": "echo hi\n"}, "SC013"),
    ("python syntax error", {"scripts/run.py": "def (:\n"}, "SC013"),
    ("--help exits non-zero", {"scripts/run.py": "import sys\nsys.exit(3)\n"}, "SC014"),
    ("--help prints nothing", {"scripts/run.py": "print('')\n"}, "SC014"),
    (
        "imports sibling skill",
        {"scripts/run.py": GOOD_SCRIPT + "\nimport other_skill  # noqa\n"},
        "SC017",
    ),
    (
        "reaches into sibling folder",
        {"scripts/run.py": GOOD_SCRIPT + "\nPATH = '../other-skill/data.json'\n"},
        "SC017",
    ),
    (
        "markdown points at sibling",
        {"SKILL.md": skill_md(body=GOOD_BODY + "\nSee skills/other-skill/SKILL.md.\n")},
        "SC017",
    ),
]


@pytest.mark.parametrize(
    ("overrides", "check_id"),
    [pytest.param(o, c, id=f"{c}-{label}") for label, o, c in ERROR_CASES],
)
def test_broken_skill_is_an_error(tmp_path, overrides, check_id):
    report = run(build_repo(tmp_path, overrides), max_lines=40)
    assert (check_id, "error") in pairs(report)
    assert report.overall == "FAIL"


def test_missing_skill_md_skips_other_checks(tmp_path):
    report = run(build_repo(tmp_path, {"SKILL.md": None}))
    result = next(s for s in report.skills if s.name == "good-skill")
    assert [f.id for f in result.findings] == ["SC001"]
    assert result.passes == []


# Repo-level and listing errors


def test_not_in_marketplace(tmp_path):
    mp = default_marketplace(["other-skill"])
    report = run(build_repo(tmp_path, marketplace=mp))
    assert ("SC015", "error") in pairs(report)


def test_marketplace_entry_points_elsewhere(tmp_path):
    mp = default_marketplace(["good-skill", "other-skill"])
    mp["plugins"][0] = {"name": "good-skill", "source": "./skills/other-skill"}
    assert ("SC015", "error") in pairs(run(build_repo(tmp_path, marketplace=mp)))


def test_marketplace_entry_with_root_source_and_no_skills_list(tmp_path):
    mp = default_marketplace(["good-skill", "other-skill"])
    mp["plugins"][0] = {"name": "good-skill", "source": "./"}
    assert ("SC015", "error") in pairs(run(build_repo(tmp_path, marketplace=mp)))


def test_not_in_readme_table(tmp_path):
    readme = default_readme(["other-skill"]) + "\nMentions good-skill outside a table.\n"
    assert ("SC016", "error") in pairs(run(build_repo(tmp_path, readme=readme)))


def test_readme_name_must_be_a_whole_word(tmp_path):
    readme = default_readme(["other-skill"]) + "| `not-good-skill` | x |\n| `good-skills` | x |\n"
    assert ("SC016", "error") in pairs(run(build_repo(tmp_path, readme=readme)))


def test_missing_readme(tmp_path):
    assert ("SC016", "error") in pairs(run(build_repo(tmp_path, readme=None)))


def test_missing_marketplace_file(tmp_path):
    report = run(build_repo(tmp_path, marketplace=None))
    assert ("SC100", "error") in repo_pairs(report)
    assert report.overall == "FAIL"
    result = next(s for s in report.skills if s.name == "good-skill")
    assert "SC015" not in result.passes  # could not be checked


def test_marketplace_invalid_json(tmp_path):
    assert ("SC100", "error") in repo_pairs(run(build_repo(tmp_path, marketplace="{nope")))


@pytest.mark.parametrize(
    "mutate",
    [
        lambda m: m.pop("owner"),
        lambda m: m.pop("plugins"),
        lambda m: m["plugins"].append(dict(m["plugins"][0])),
        lambda m: m["plugins"][0].pop("source"),
        lambda m: m["plugins"][1].update(source="skills/other-skill"),
        lambda m: m["plugins"][1].update(source="./../x"),
        lambda m: m["plugins"].append({"name": "claude-tool", "source": "./skills/x"}),
    ],
    ids=[
        "no-owner",
        "no-plugins",
        "duplicate-name",
        "no-source",
        "source-without-dot-slash",
        "source-with-dotdot",
        "reserved-prefix",
    ],
)
def test_marketplace_structure_errors(tmp_path, mutate):
    mp = default_marketplace(["good-skill", "other-skill"])
    mutate(mp)
    assert ("SC100", "error") in repo_pairs(run(build_repo(tmp_path, marketplace=mp)))


# ---------------------------------------------------------------------------------------
# Warnings and info
# ---------------------------------------------------------------------------------------

WARNING_CASES = [
    (
        "description with no when-clause",
        {"SKILL.md": skill_md(description="Summarises the input files for the whole repository.")},
        "SC006",
    ),
    (
        "bare if is not a when cue",
        {"SKILL.md": skill_md(description="Handles the stuff in the repo if that is needed here.")},
        "SC006",
    ),
    (
        "description too short on the what side",
        {"SKILL.md": skill_md(description="Use when the user asks.")},
        "SC006",
    ),
    (
        "first person description",
        {"SKILL.md": skill_md(description="I check skills for the repo. Use when the user asks.")},
        "SC007",
    ),
    (
        "second person description",
        {
            "SKILL.md": skill_md(
                description="Checks skills so you can ship. Use when the user asks."
            )
        },
        "SC007",
    ),
    ("unknown frontmatter key", {"SKILL.md": skill_md(extra="colour: blue")}, "SC008"),
    (
        "compatibility too long",
        {"SKILL.md": skill_md(extra=f"compatibility: {'x' * 501}")},
        "SC008",
    ),
    (
        "listing cap exceeded",
        {
            "SKILL.md": skill_md(
                description="Does a thing for repos. Use when the user asks. " + "y" * 900,
                extra=f"when_to_use: {'z' * 700}",
            )
        },
        "SC005",
    ),
    ("unreferenced file", {"assets/orphan.txt": "x"}, "SC011"),
    (
        "no gotchas section",
        {
            "SKILL.md": skill_md(
                body="# Skill\n\nRun `scripts/run.py`.\nSee [g](references/guide.md).\n"
            )
        },
        "SC012",
    ),
    (
        "long reference without toc",
        {
            "references/long.md": LONG_REF,
            "SKILL.md": skill_md(body=GOOD_BODY + "\nAlso `references/long.md`.\n"),
        },
        "SC018",
    ),
    (
        "backslash path",
        {"SKILL.md": skill_md(body=GOOD_BODY + "\nRun scripts\\run.py on Windows.\n")},
        "SC010",
    ),
    (
        "link leaves the skill folder",
        {"SKILL.md": skill_md(body=GOOD_BODY + "\nSee [x](../../README.md).\n")},
        "SC010",
    ),
]


@pytest.mark.parametrize(
    ("overrides", "check_id"),
    [pytest.param(o, c, id=f"{c}-{label}") for label, o, c in WARNING_CASES],
)
def test_warning_cases(tmp_path, overrides, check_id):
    report = run(build_repo(tmp_path, overrides))
    assert (check_id, "warning") in pairs(report)
    assert (check_id, "error") not in pairs(report)
    assert report.overall == "PASS"  # warnings never fail the run


def test_claude_code_only_keys_are_info_not_warnings(tmp_path):
    extra = "disable-model-invocation: true\nallowed-tools: Bash"
    report = run(build_repo(tmp_path, {"SKILL.md": skill_md(extra=extra)}))
    found = pairs(report)
    assert ("SC008", "info") in found
    assert ("SC008", "warning") not in found and ("SC008", "error") not in found
    finding = next(f for f in report.skills[0].findings if f.id == "SC008" and f.severity == "info")
    assert "disable-model-invocation" in finding.message
    assert finding.message.startswith("Claude Code-only keys: disable-model-invocation. ")
    assert "claude.ai" in finding.message and "reject" in finding.message
    assert report.overall == "PASS"


def test_python_script_without_shebang_is_info(tmp_path):
    script = GOOD_SCRIPT.split("\n", 1)[1]
    report = run(build_repo(tmp_path, {"scripts/run.py": script}))
    assert ("SC013", "info") in pairs(report)
    assert ("SC013", "error") not in pairs(report)


def test_helper_module_used_by_a_script_is_not_unreferenced(tmp_path):
    files = {
        "scripts/_helper.py": "VALUE = 1\n",
        "scripts/run.py": "import _helper\n" + GOOD_SCRIPT,
    }
    report = run(build_repo(tmp_path, files))
    assert ("SC011", "warning") not in pairs(report)
    assert not any(e for e in pairs(report) if e[1] == "error")


def test_directory_mention_references_everything_inside(tmp_path):
    files = {
        "assets/a.txt": "a",
        "SKILL.md": skill_md(body=GOOD_BODY + "\nTemplates live in `assets/`.\n"),
    }
    assert ("SC011", "warning") not in pairs(run(build_repo(tmp_path, files)))


def test_placeholder_paths_are_not_checked(tmp_path):
    body = (
        GOOD_BODY + "\nWrites `scripts/<name>.py` and `references/*.md` and `scripts/{a,b}.py`.\n"
    )
    assert ("SC010", "error") not in pairs(
        run(build_repo(tmp_path, {"SKILL.md": skill_md(body=body)}))
    )


def test_skill_dir_variable_prefix_is_understood(tmp_path):
    body = GOOD_BODY + '\nRun `python3 "${CLAUDE_SKILL_DIR}/scripts/gone.py"`.\n'
    report = run(build_repo(tmp_path, {"SKILL.md": skill_md(body=body)}))
    assert ("SC010", "error") in pairs(report)


def test_orphan_marketplace_entry_is_a_warning(tmp_path):
    mp = default_marketplace(["good-skill", "other-skill"])
    mp["plugins"].append({"name": "ghost", "source": "./skills/ghost"})
    report = run(build_repo(tmp_path, marketplace=mp))
    assert ("SC101", "warning") in repo_pairs(report)
    assert report.overall == "PASS"


def test_no_exec_skips_help_check(tmp_path):
    overrides = {"scripts/run.py": "#!/usr/bin/env python3\nimport sys\nsys.exit(3)\n"}
    report = run(build_repo(tmp_path, overrides), scripts=False)
    assert ("SC014", "error") not in pairs(report)
    result = next(s for s in report.skills if s.name == "good-skill")
    assert "SC014" not in result.passes


def test_help_timeout_is_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(lint, "HELP_TIMEOUT_SECONDS", 1)
    overrides = {"scripts/run.py": "#!/usr/bin/env python3\nimport time\ntime.sleep(5)\n"}
    assert ("SC014", "error") in pairs(run(build_repo(tmp_path, overrides)))


def test_max_lines_is_configurable(tmp_path):
    root = build_repo(tmp_path)
    assert ("SC009", "error") not in pairs(run(root, max_lines=500))
    assert ("SC009", "error") in pairs(run(root, max_lines=3))


# ---------------------------------------------------------------------------------------
# Command line behaviour
# ---------------------------------------------------------------------------------------


def test_cli_exit_codes_and_markdown(tmp_path, capsys):
    root = build_repo(tmp_path)
    assert lint.main(["--root", str(root), "--no-log"]) == 0
    out = capsys.readouterr().out
    assert "**Overall: PASS**" in out and "## good-skill — PASS" in out

    (root / "skills" / "good-skill" / "SKILL.md").write_text("no frontmatter")
    assert lint.main(["--root", str(root), "--no-log"]) == 1
    out = capsys.readouterr().out
    assert "**Overall: FAIL**" in out and "## good-skill — FAIL" in out
    assert "**Errors**" in out and "SC001" in out and "**Passes**" in out


def test_cli_skill_filter_and_unknown_skill(tmp_path, capsys):
    root = build_repo(tmp_path)
    assert lint.main(["--root", str(root), "--no-log", "--skill", "other-skill", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [s["name"] for s in data["skills"]] == ["other-skill"]
    assert lint.main(["--root", str(root), "--no-log", "--skill", "nope"]) == 2
    assert "no such skill" in capsys.readouterr().err


def test_cli_json_shape(tmp_path, capsys):
    root = build_repo(tmp_path, {"assets/orphan.txt": "x"})
    assert lint.main(["--root", str(root), "--no-log", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["overall"] == "PASS"
    assert data["summary"] == {"skills": 2, "errors": 0, "warnings": 1, "info": 0}
    good = next(s for s in data["skills"] if s["name"] == "good-skill")
    assert good["findings"][0]["id"] == "SC011"
    assert {"id", "severity", "message", "fix"} <= set(good["findings"][0])


def test_cli_max_lines_flag(tmp_path, capsys):
    root = build_repo(tmp_path)
    assert lint.main(["--root", str(root), "--no-log", "--max-lines", "3"]) == 1
    assert "SC009" in capsys.readouterr().out


def test_run_log_appends_one_line_per_run(tmp_path, capsys):
    root = build_repo(tmp_path / "repo")
    log = tmp_path / "runs.log"
    for _ in range(2):
        lint.main(["--root", str(root), "--log-file", str(log)])
    lines = log.read_text().splitlines()
    assert len(lines) == 2
    pattern = (
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z skills=good-skill,other-skill "
        r"errors=0 warnings=0 result=PASS"
    )
    assert all(re.fullmatch(pattern, line) for line in lines)


def test_run_log_records_errors_and_filtered_skills(tmp_path, capsys):
    root = build_repo(tmp_path / "repo", {"scripts/run.py": "def (:\n"})
    log = tmp_path / "runs.log"
    lint.main(["--root", str(root), "--log-file", str(log), "--skill", "good-skill"])
    assert re.search(r" skills=good-skill errors=1 warnings=\d+ result=FAIL$", log.read_text())


def test_no_log_flag_writes_nothing(tmp_path, capsys):
    root = build_repo(tmp_path / "repo")
    log = tmp_path / "runs.log"
    lint.main(["--root", str(root), "--no-log", "--log-file", str(log)])
    assert not log.exists()


def test_root_is_found_from_a_subdirectory(tmp_path, monkeypatch):
    root = build_repo(tmp_path)
    monkeypatch.chdir(root / "skills" / "good-skill" / "scripts")
    assert lint.find_root(Path.cwd()) == root


def test_script_runs_standalone_and_answers_help(tmp_path):
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True, check=False
    )
    assert proc.returncode == 0
    for flag in ("--skill", "--max-lines", "--json"):
        assert flag in proc.stdout

    root = build_repo(tmp_path, {"SKILL.md": "broken"})
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root), "--no-log"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    assert "FAIL" in proc.stdout
