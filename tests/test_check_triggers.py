"""Tests for skills/skill-check/scripts/check_triggers.py. None of these call the API."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "skills" / "skill-check" / "scripts" / "check_triggers.py"
FIXTURES = Path(__file__).resolve().parent / "fixtures"

_spec = importlib.util.spec_from_file_location("check_triggers", SCRIPT)
triggers = importlib.util.module_from_spec(_spec)
sys.modules["check_triggers"] = triggers
_spec.loader.exec_module(triggers)

POSITIVE = (FIXTURES / "skill_invoked.stream.jsonl").read_text()
NEGATIVE = (FIXTURES / "no_skill.stream.jsonl").read_text()


# ---------------------------------------------------------------------------------------
# Parsing the stream-json output (real captured fixture)
# ---------------------------------------------------------------------------------------


def test_real_capture_detects_the_skill_call():
    res = triggers.parse_stream(POSITIVE)
    assert res.invoked == ["skilltrial:skill-check"]
    assert "skilltrial:skill-check" in res.loaded
    assert res.saw_assistant
    # The real run ended with error_max_turns (because of --max-turns 1). That is not a failure.
    assert res.result_subtype == "error_max_turns"
    assert res.error == ""
    assert res.cost_usd > 0


def test_negative_fixture_has_no_skill_call():
    res = triggers.parse_stream(NEGATIVE)
    assert res.invoked == []
    assert res.error == ""
    assert res.saw_assistant


@pytest.mark.parametrize(
    ("invoked", "skill", "expected"),
    [
        ("skilltrial:skill-check", "skill-check", True),
        ("skill-check", "skill-check", True),
        ("plugin:skill-check", "skill-check", True),
        ("skilltrial:other-skill", "skill-check", False),
        ("my-skill-check", "skill-check", False),
        ("skill-check-extra", "skill-check", False),
        ("skilltrial:skill-check-extra", "skill-check", False),
    ],
)
def test_skill_matches(invoked, skill, expected):
    assert triggers.skill_matches(invoked, skill) is expected


def test_a_different_skill_does_not_count():
    other = POSITIVE.replace('"skill": "skilltrial:skill-check"', '"skill": "engineering:debug"')
    res = triggers.parse_stream(other)
    assert res.invoked == ["engineering:debug"]
    assert not any(triggers.skill_matches(s, "skill-check") for s in res.invoked)


def test_subagent_events_and_junk_lines_are_ignored():
    lines = POSITIVE.splitlines()
    nested = json.loads(lines[1])
    nested["parent_tool_use_id"] = "toolu_parent"
    nested["message"]["content"][0]["input"]["skill"] = "inner:skill"
    text = "not json at all\n\n[1, 2]\n" + "\n".join([lines[0], json.dumps(nested), *lines[1:]])
    res = triggers.parse_stream(text)
    assert res.invoked == ["skilltrial:skill-check"]


def test_login_failure_is_an_error_not_a_miss():
    events = [
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "Not logged in"}]}},
        {
            "type": "result",
            "subtype": "error_during_execution",
            "is_error": True,
            "result": "Not logged in",
        },
    ]
    res = triggers.parse_stream("\n".join(json.dumps(e) for e in events))
    assert "Not logged in" in res.error


def test_empty_output_is_an_error():
    assert "no assistant message" in triggers.parse_stream("").error


def test_budget_exceeded_after_the_skill_call_still_counts():
    lines = POSITIVE.splitlines()
    result = json.loads(lines[-1])
    result["subtype"] = "error_max_budget_usd"
    res = triggers.parse_stream("\n".join([*lines[:-1], json.dumps(result)]))
    assert res.error == "" and res.invoked == ["skilltrial:skill-check"]


# ---------------------------------------------------------------------------------------
# triggers.yaml
# ---------------------------------------------------------------------------------------


def write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_load_triggers(tmp_path):
    data = write(tmp_path / "t.yaml", "should_trigger: [a]\nshould_not_trigger: [b, c]\n")
    loaded = triggers.load_triggers(data)
    assert loaded.cases() == [("a", True), ("b", False), ("c", False)]
    only = triggers.load_triggers(write(tmp_path / "u.yaml", "should_trigger: [a]\n"))
    assert only.should_not_trigger == []


@pytest.mark.parametrize(
    "text",
    [
        "- a\n- b\n",
        "should_trigger: not-a-list\n",
        "should_trigger: [1, 2]\n",
        "should_trigger: ['']\n",
        "should_trigger: [a]\nshould_nt_trigger: [b]\n",
        "should_trigger: []\nshould_not_trigger: []\n",
        "should_trigger: [unclosed\n",
        "should_trigger: [{flaky: true}]\n",  # mapping without a prompt
        "should_trigger: [{prompt: a, flaky: 'yes'}]\n",  # flaky must be a boolean
        "should_trigger: [{prompt: a, runs: 5}]\n",  # unknown key
        "should_trigger: [{prompt: ''}]\n",
    ],
)
def test_load_triggers_rejects_bad_files(tmp_path, text):
    with pytest.raises(triggers.TriggerFileError):
        triggers.load_triggers(write(tmp_path / "t.yaml", text))


def test_load_triggers_reads_flaky_entries(tmp_path):
    text = (
        "should_trigger:\n  - plain\n  - {prompt: wobbly, flaky: true}\n"
        "should_not_trigger:\n  - prompt: other\n  - {prompt: steady, flaky: false}\n"
    )
    loaded = triggers.load_triggers(write(tmp_path / "t.yaml", text))
    assert loaded.cases() == [
        ("plain", True),
        ("wobbly", True),
        ("other", False),
        ("steady", False),
    ]
    assert loaded.flaky == {"wobbly"}
    assert (
        triggers.load_triggers(write(tmp_path / "u.yaml", "should_trigger: [a]\n")).flaky == set()
    )


def test_repo_preflight_marks_only_prompt_5_flaky():
    loaded = triggers.load_triggers(REPO_ROOT / "skills/repo-preflight/tests/triggers.yaml")
    assert (len(loaded.should_trigger), len(loaded.should_not_trigger)) == (5, 3)
    assert loaded.flaky == {loaded.should_trigger[4]}
    assert "API keys" in loaded.should_trigger[4]


def test_skill_check_own_trigger_file_has_the_required_shape():
    loaded = triggers.load_triggers(REPO_ROOT / "skills/skill-check/tests/triggers.yaml")
    assert len(loaded.should_trigger) == 5
    assert len(loaded.should_not_trigger) == 3


# ---------------------------------------------------------------------------------------
# End to end through the CLI with a fake `claude`
# ---------------------------------------------------------------------------------------

FAKE_CLAUDE = """#!{python}
import json, sys
prompt = sys.stdin.read()
with open({argv_log!r}, "a") as log:
    log.write(json.dumps({{"argv": sys.argv[1:], "prompt": prompt}}) + "\\n")
fixture = {positive!r} if "check my skills" in prompt else {negative!r}
sys.stdout.write(open(fixture).read())
sys.exit(1)  # real claude exits 1 here too (error_max_turns)
"""


def make_fake_claude(tmp_path: Path, body: str | None = None) -> tuple[Path, Path]:
    log = tmp_path / "argv.jsonl"
    fake = tmp_path / "fake-claude"
    fake.write_text(
        body
        or FAKE_CLAUDE.format(
            python=sys.executable,
            argv_log=str(log),
            positive=str(FIXTURES / "skill_invoked.stream.jsonl"),
            negative=str(FIXTURES / "no_skill.stream.jsonl"),
        )
    )
    fake.chmod(0o755)
    return fake, log


def make_repo(tmp_path: Path, should: list[str], should_not: list[str]) -> Path:
    root = tmp_path / "repo"
    skill = root / "skills" / "skill-check"
    (skill / "tests").mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        '---\nname: skill-check\ndescription: "Checks skills. Use when the user asks to check."\n'
        "---\n# x\n"
    )
    cases = {"should_trigger": should, "should_not_trigger": should_not}
    (skill / "tests" / "triggers.yaml").write_text(json.dumps(cases))  # JSON is valid YAML
    other = root / "skills" / "no-tests"
    other.mkdir(parents=True)
    (other / "SKILL.md").write_text("---\nname: no-tests\ndescription: x\n---\n")
    return root


def cli(root: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root), *extra],
        capture_output=True,
        text=True,
        check=False,
    )


def test_headless_run_is_labelled_tested_and_passes(tmp_path):
    fake, log = make_fake_claude(tmp_path)
    root = make_repo(tmp_path, ["check my skills"], ["write a function"])
    proc = cli(root, "--claude-bin", str(fake), "--max-budget-usd", "0.25", "--model", "haiku")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "skill-check — PASS (tested)" in proc.stdout
    assert "2/2 prompts behaved as expected" in proc.stdout
    assert "no-tests: no tests/triggers.yaml" in proc.stdout
    assert "judged" not in proc.stdout.replace("never", "")
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert [c["prompt"] for c in calls] == ["check my skills", "write a function"]
    argv = calls[0]["argv"]
    for flag in ("-p", "--verbose", "--no-session-persistence", "--plugin-dir"):
        assert flag in argv
    assert argv[argv.index("--output-format") + 1] == "stream-json"
    assert argv[argv.index("--max-turns") + 1] == "1"
    assert argv[argv.index("--max-budget-usd") + 1] == "0.25"
    assert argv[argv.index("--model") + 1] == "haiku"
    assert "check my skills" not in argv  # the prompt goes through stdin


def test_a_miss_exits_1_and_asks_before_editing(tmp_path):
    fake, _ = make_fake_claude(tmp_path)
    root = make_repo(tmp_path, ["write a function"], ["check my skills"])
    proc = cli(root, "--claude-bin", str(fake))
    assert proc.returncode == 1
    assert "skill-check — FAIL (tested)" in proc.stdout
    assert "write a function` should have triggered" in proc.stdout
    assert "check my skills` should not have triggered" in proc.stdout
    assert "Do not edit the description" in proc.stdout


def test_json_output(tmp_path):
    fake, _ = make_fake_claude(tmp_path)
    root = make_repo(tmp_path, ["check my skills"], ["write a function"])
    proc = cli(root, "--claude-bin", str(fake), "--json")
    data = json.loads(proc.stdout)
    skill = data["skills"][0]
    assert skill["method"] == "tested"
    assert [p["status"] for p in skill["prompts"]] == ["ok", "ok"]
    assert skill["prompts"][0]["triggered"] == 1


def test_runs_flag_repeats_each_prompt(tmp_path):
    fake, log = make_fake_claude(tmp_path)
    root = make_repo(tmp_path, ["check my skills"], [])
    proc = cli(root, "--claude-bin", str(fake), "--runs", "3")
    assert proc.returncode == 0
    assert "| 3/3 |" in proc.stdout
    assert len(log.read_text().splitlines()) == 3


FLAKY_CLAUDE = """#!{python}
import json, sys
prompt = sys.stdin.read()
counter = {counter!r}
try:
    n = int(open(counter).read())
except OSError:
    n = 0
open(counter, "w").write(str(n + 1))
with open({argv_log!r}, "a") as log:
    log.write(json.dumps({{"prompt": prompt}}) + "\\n")
hit = {pattern!r}[n % len({pattern!r})] == "T"
sys.stdout.write(open({positive!r} if hit else {negative!r}).read())
sys.exit(1)
"""


def flaky_setup(tmp_path: Path, pattern: str) -> tuple[Path, Path, Path]:
    """A fake claude whose Nth call triggers the skill if pattern[N] is T (it cycles)."""
    log = tmp_path / "calls.jsonl"
    fake = tmp_path / "flaky-claude"
    fake.write_text(
        FLAKY_CLAUDE.format(
            python=sys.executable,
            counter=str(tmp_path / "counter"),
            argv_log=str(log),
            pattern=pattern,
            positive=str(FIXTURES / "skill_invoked.stream.jsonl"),
            negative=str(FIXTURES / "no_skill.stream.jsonl"),
        )
    )
    fake.chmod(0o755)
    root = make_repo(tmp_path, [{"prompt": "wobbly one", "flaky": True}, "steady one"], [])
    return fake, log, root


def prompts_run(log: Path) -> list[str]:
    return [json.loads(line)["prompt"] for line in log.read_text().splitlines()]


def test_flaky_prompt_defaults_to_3_runs_and_a_majority_passes(tmp_path):
    fake, log, root = flaky_setup(tmp_path, "TFTT")  # wobbly: T F T = 2/3, steady: T
    proc = cli(root, "--claude-bin", str(fake))
    assert proc.returncode == 0, proc.stdout
    assert prompts_run(log) == ["wobbly one"] * 3 + ["steady one"]  # other prompts stay at 1 run
    assert "wobbly one _(flaky)_ | yes | 2/3 | ok" in proc.stdout
    assert "steady one | yes | 1/1 | ok" in proc.stdout
    assert "majority vote over 3 runs" in proc.stdout


def test_flaky_prompt_that_triggers_in_a_minority_of_runs_is_a_miss(tmp_path):
    fake, _, root = flaky_setup(tmp_path, "FFTT")  # wobbly: F F T = 1/3
    proc = cli(root, "--claude-bin", str(fake))
    assert proc.returncode == 1
    assert "wobbly one _(flaky)_ | yes | 1/3 | miss" in proc.stdout


def test_explicit_runs_overrides_the_flaky_default_for_every_prompt(tmp_path):
    fake, log, root = flaky_setup(tmp_path, "TTTT")
    assert cli(root, "--claude-bin", str(fake), "--runs", "1").returncode == 0
    assert prompts_run(log) == ["wobbly one", "steady one"]


def test_json_marks_flaky_prompts(tmp_path):
    fake, _, root = flaky_setup(tmp_path, "TTTT")
    data = json.loads(cli(root, "--claude-bin", str(fake), "--json").stdout)
    flags = {p["prompt"]: (p["flaky"], p["runs"]) for p in data["skills"][0]["prompts"]}
    assert flags == {"wobbly one": (True, 3), "steady one": (False, 1)}


def test_runs_below_1_is_a_usage_error(tmp_path):
    root = make_repo(tmp_path, ["a"], [])
    assert cli(root, "--runs", "0").returncode == 2


def test_failing_claude_in_auto_mode_falls_back_to_judged(tmp_path):
    broken, log = make_fake_claude(tmp_path, "#!/bin/sh\necho 'Not logged in' >&2\nexit 1\n")
    root = make_repo(tmp_path, ["check my skills"], ["write a function"])
    proc = cli(root, "--claude-bin", str(broken))
    assert proc.returncode == 0
    assert "judged" in proc.stdout and "not tested" in proc.stdout
    assert "Headless run failed" in proc.stdout
    assert "_pending_" in proc.stdout
    assert "(tested)" not in proc.stdout


def test_failing_claude_in_headless_mode_is_exit_2(tmp_path):
    broken, _ = make_fake_claude(tmp_path, "#!/bin/sh\nexit 1\n")
    root = make_repo(tmp_path, ["check my skills"], [])
    proc = cli(root, "--claude-bin", str(broken), "--mode", "headless")
    assert proc.returncode == 2
    assert "error:" in proc.stdout


def test_missing_claude_falls_back_to_judged(tmp_path):
    root = make_repo(tmp_path, ["check my skills"], ["write a function"])
    proc = cli(root, "--claude-bin", "definitely-not-installed-claude")
    assert proc.returncode == 0
    assert "judged" in proc.stdout and "not found" in proc.stdout
    assert "Description: Checks skills." in proc.stdout


def test_missing_claude_in_headless_mode_is_exit_2(tmp_path):
    root = make_repo(tmp_path, ["check my skills"], [])
    proc = cli(root, "--claude-bin", "definitely-not-installed-claude", "--mode", "headless")
    assert proc.returncode == 2


def test_judge_mode_never_runs_claude(tmp_path):
    fake, log = make_fake_claude(tmp_path)
    root = make_repo(tmp_path, ["check my skills"], ["write a function"])
    proc = cli(root, "--claude-bin", str(fake), "--mode", "judge")
    assert proc.returncode == 0
    assert not log.exists()
    assert "verdicts pending" in proc.stdout


def test_skill_that_did_not_load_is_an_error_not_a_miss(tmp_path):
    fake, _ = make_fake_claude(tmp_path)
    root = make_repo(tmp_path, ["check my skills"], [])
    renamed = root / "skills" / "renamed"
    (root / "skills" / "skill-check").rename(renamed)
    proc = cli(root, "--claude-bin", str(fake), "--mode", "headless")
    assert proc.returncode == 2
    assert "was not loaded by claude" in proc.stdout


def test_unknown_skill_and_bad_triggers_file(tmp_path):
    root = make_repo(tmp_path, ["a"], [])
    assert cli(root, "--skill", "nope").returncode == 2
    (root / "skills" / "skill-check" / "tests" / "triggers.yaml").write_text("- nope\n")
    assert cli(root, "--mode", "judge").returncode == 2


def test_wrapper_plugin_contains_only_the_skill(tmp_path):
    skill = tmp_path / "skills" / "demo"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: demo\ndescription: x\n---\n")
    (tmp_path / "out").mkdir()
    wrapper = triggers.make_wrapper(skill, tmp_path / "out")
    manifest = json.loads((wrapper / ".claude-plugin" / "plugin.json").read_text())
    assert manifest["name"] == triggers.PLUGIN_NAME
    assert (wrapper / "skills" / "demo" / "SKILL.md").is_file()
    assert [p.name for p in (wrapper / "skills").iterdir()] == ["demo"]


def test_script_answers_help():
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True, check=False
    )
    assert proc.returncode == 0
    for flag in ("--mode", "--runs", "--max-budget-usd", "--json"):
        assert flag in proc.stdout
