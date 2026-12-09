"""Tests for skills/repo-preflight/scripts/preflight.py using throwaway fixture repos.

Fixture repos are built in tmp_path: one clean, and a broken one for each check. Fake secrets
come from conftest.py, assembled from pieces so this file never holds a complete token.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys

import preflight
import pytest
from conftest import PREFLIGHT_SCRIPTS, REPO_ROOT, write_exe, write_files

SCRIPT = PREFLIGHT_SCRIPTS / "preflight.py"
needs_ruff = pytest.mark.skipif(
    preflight.resolve_tool("ruff", REPO_ROOT) is None, reason="ruff is not installed"
)
needs_pytest = pytest.mark.skipif(
    preflight.resolve_tool("pytest", REPO_ROOT) is None, reason="pytest is not installed"
)


REAL_LOG = REPO_ROOT / "skills" / "repo-preflight" / "runs.log"


@pytest.fixture(autouse=True)
def _never_write_the_real_run_log(monkeypatch):
    """Tests must pass --no-log or --log-file; fail loudly if one would touch the real log."""
    real = preflight.append_run_log

    def guarded(path, report):
        assert path.resolve() != REAL_LOG.resolve(), "a test wrote to the real runs.log"
        real(path, report)

    monkeypatch.setattr(preflight, "append_run_log", guarded)


def run(root, *ids):
    return preflight.run_checks(root, list(ids) or list(preflight.CHECKS))


def one(root, check_id):
    return next(r for r in run(root, check_id).results if r.id == check_id)


def messages(result):
    return [f.message for f in result.findings]


# --- clean repo ---------------------------------------------------------------------------


@needs_ruff
@needs_pytest
def test_clean_repo_passes_with_no_warnings(make_repo):
    report = run(make_repo())
    by_id = {r.id: r for r in report.results}
    assert report.verdict == "PASS"
    assert (report.errors, report.warnings) == (0, 0)
    assert by_id["RP003"].skipped == "not configured"  # no type checker configured
    for check_id in ("RP001", "RP002", "RP004", "RP005", "RP006", "RP007", "RP008"):
        assert by_id[check_id].status == "PASS", check_id
    assert by_id["RP009"].status == "PASS" and by_id["RP010"].status == "PASS"


def test_unconfigured_checks_are_reported_as_skipped_never_dropped(make_repo, monkeypatch):
    monkeypatch.setattr(preflight, "resolve_tool", lambda name, root: None)
    root = make_repo({"tests/test_app.py": None, "pyproject.toml": None})
    report = run(root)
    assert [r.id for r in report.results] == list(preflight.CHECKS)
    by_id = {r.id: r for r in report.results}
    for check_id in ("RP001", "RP002", "RP003", "RP004"):
        assert by_id[check_id].skipped == "not configured"
    text = preflight.render_markdown(report)
    assert text.count("SKIPPED (not configured)") == 4
    assert "skipped (not configured)" in text


# --- RP001 / RP002 ruff -------------------------------------------------------------------


@needs_ruff
def test_rp001_unused_import_is_an_error(make_repo):
    root = make_repo({"app.py": "import os\n"})
    result = one(root, "RP001")
    assert result.status == "FAIL"
    assert "1 violation" in result.findings[0].message
    assert any("F401" in line for line in result.findings[0].detail)
    assert result.findings[0].fix.startswith("ruff check --fix")


@needs_ruff
def test_rp002_unformatted_file_is_an_error_with_the_fix_command(make_repo):
    root = make_repo({"app.py": "def add(a:int,b:int)->int:\n    return a+b\n"})
    assert one(root, "RP001").status == "PASS"
    result = one(root, "RP002")
    assert result.status == "FAIL"
    assert result.findings[0].fix == "ruff format ."
    assert "app.py" in result.findings[0].detail[0]


@pytest.mark.parametrize(
    "output",
    [
        "Would reformat: a/app.py\nWould reformat: b.py\n2 files would be reformatted\n",
        "unformatted: File would be reformatted\n --> a/app.py:1:11\n  |\n\n"
        "unformatted: File would be reformatted\n --> b.py:3:1\n  |\n1 file would be reformatted\n",
    ],
)
def test_unformatted_files_parses_old_and_new_ruff_output(output):
    assert preflight.unformatted_files(output) == ["a/app.py", "b.py"]


def test_ruff_configured_but_missing_is_a_warning(make_repo, monkeypatch):
    monkeypatch.setattr(preflight, "resolve_tool", lambda name, root: None)
    result = one(make_repo(), "RP001")
    assert (result.errors, result.warnings) == (0, 1)
    assert "configured but not installed" in result.findings[0].message


@needs_ruff
def test_ruff_runs_without_config_when_installed(make_repo):
    result = one(make_repo({"pyproject.toml": None}), "RP001")
    assert result.skipped is None and result.status == "PASS"


# --- RP003 type check ---------------------------------------------------------------------

MYPY_CONFIG = {"pyproject.toml": '[project]\nname = "x"\n\n[tool.mypy]\nstrict = true\n'}


def test_rp003_failing_checker_is_an_error(make_repo):
    root = make_repo(MYPY_CONFIG)
    write_exe(root / ".venv" / "bin" / "mypy", 'echo "app.py:1: error: boom"\nexit 1\n')
    result = one(root, "RP003")
    assert result.status == "FAIL"
    assert result.findings[0].detail == ["app.py:1: error: boom"]


def test_rp003_passing_checker(make_repo):
    root = make_repo(MYPY_CONFIG)
    write_exe(root / ".venv" / "bin" / "mypy", "exit 0\n")
    assert one(root, "RP003").passes == ["mypy passed"]


def test_rp003_configured_but_not_installed_is_a_warning(make_repo, monkeypatch):
    real = preflight.resolve_tool
    monkeypatch.setattr(preflight, "resolve_tool", lambda n, r: None if n == "mypy" else real(n, r))
    result = one(make_repo(MYPY_CONFIG), "RP003")
    assert (result.errors, result.warnings) == (0, 1)
    assert "mypy is configured but not installed" in messages(result)


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"mypy.ini": "[mypy]\nstrict = True\n"}, ["mypy"]),
        ({"setup.cfg": "[mypy]\nstrict = True\n"}, ["mypy"]),
        ({"pyrightconfig.json": "{}\n"}, ["pyright"]),
        ({"pyproject.toml": '[tool.pyright]\ninclude = ["."]\n'}, ["pyright"]),
        ({}, []),
    ],
)
def test_type_checker_detection(make_repo, files, expected):
    assert preflight._type_checkers(preflight.Ctx(make_repo(files))) == expected


# --- RP004 pytest -------------------------------------------------------------------------


@needs_pytest
def test_rp004_failing_test_is_an_error(make_repo):
    root = make_repo({"tests/test_app.py": "def test_bad() -> None:\n    assert False\n"})
    result = one(root, "RP004")
    assert result.status == "FAIL"
    assert "1 failed" in result.findings[0].message


@needs_pytest
def test_rp004_passes_and_reports_the_summary(make_repo):
    assert "1 passed" in one(make_repo(), "RP004").passes[0]


def test_rp004_no_tests_means_skipped(make_repo):
    result = one(make_repo({"tests/test_app.py": None}), "RP004")
    assert result.skipped == "not configured"


def test_rp004_guards_against_running_itself(make_repo, monkeypatch):
    monkeypatch.setenv("PREFLIGHT_RUNNING", "1")
    assert one(make_repo(), "RP004").skipped == "nested run"


# --- RP005 secrets ------------------------------------------------------------------------


def test_rp005_secret_is_an_error_and_is_masked_everywhere(make_repo, fake):
    root = make_repo({"config.py": f'KEY = "{fake.anthropic}"\n'})
    report = run(root, "RP005")
    result = report.results[4]
    assert result.status == "FAIL" and report.verdict == "FAIL"
    assert result.findings[0].location == "config.py:1"
    for text in (preflight.render_markdown(report), preflight.render_json(report)):
        assert fake.anthropic not in text
        assert fake.anthropic[-4:] in text


def test_rp005_committed_env_file_is_an_error(make_repo):
    root = make_repo({".env": "A=1\n", ".gitignore": ""})
    assert "committed .env file: (file)" in messages(one(root, "RP005"))


def test_rp005_suppressed_findings_are_listed_not_hidden(make_repo, fake):
    root = make_repo({"fixture.py": f'KEY = "{fake.anthropic}"  # {fake.marker}\n'})
    report = run(root, "RP005")
    result = report.results[4]
    assert result.errors == 0 and report.verdict == "PASS"
    assert len(result.suppressed) == 1
    text = preflight.render_markdown(report)
    assert "allowed (1 suppressed)" in text
    assert "Allowed: 1 secret finding(s) suppressed" in text
    assert fake.anthropic not in text
    assert json.loads(preflight.render_json(report))["checks"][4]["suppressed"]


def test_rp005_staged_only_secret_is_found(make_repo, fake, git_cmd):
    root = make_repo()
    write_files(root, {"app.py": f'KEY = "{fake.github}"\n'})
    git_cmd(root, "add", "app.py")
    write_files(root, {"app.py": "KEY = None\n"})
    assert one(root, "RP005").status == "FAIL"


def test_rp005_not_a_git_repo_is_skipped(make_repo):
    assert one(make_repo(use_git=False), "RP005").skipped == "not a git repo"


# --- RP006 / RP007 / RP008 hygiene --------------------------------------------------------


def test_rp006_large_file_is_a_warning_not_an_error(make_repo):
    root = make_repo({"big.bin": b"\0" * (6 * 1024 * 1024), "small.bin": b"\0" * 1024})
    report = run(root, "RP006")
    result = report.results[5]
    assert (result.errors, result.warnings) == (0, 1)
    assert result.findings[0].location == "big.bin"
    assert "6.0 MB" in result.findings[0].message
    assert report.verdict == "PASS"


def test_rp007_tracked_junk_is_a_warning(make_repo):
    root = make_repo(
        {
            ".gitignore": None,
            "pkg/__pycache__/x.cpython-311.pyc": "x",
            "pkg/__pycache__/y.cpython-311.pyc": "y",
            ".DS_Store": "x",
            ".venv/pyvenv.cfg": "x",
        },
        force_add=True,
    )
    report = run(root, "RP007")
    result = report.results[6]
    assert result.errors == 0 and report.verdict == "PASS"
    by_location = {f.location: f for f in result.findings}
    assert set(by_location) == {"pkg/__pycache__/", ".DS_Store", ".venv/"}
    assert "2 file(s)" in by_location["pkg/__pycache__/"].message
    assert by_location[".DS_Store"].fix.startswith("git rm -r --cached .DS_Store")


def test_rp007_file_matching_a_gitignore_rule_is_reported(make_repo):
    root = make_repo({"secrets.local": "x"}, force_add=True)
    (root / ".gitignore").write_text("secrets.local\n")
    assert [f.location for f in one(root, "RP007").findings] == ["secrets.local"]


def test_rp007_clean_repo_passes(make_repo):
    assert one(make_repo(), "RP007").status == "PASS"


def test_rp008_conflict_markers_are_an_error(make_repo, conflict):
    body = f"keep\n{conflict.start}\nours\n{conflict.mid}\ntheirs\n{conflict.end}\n"
    result = one(make_repo({"notes.txt": body}), "RP008")
    assert result.status == "FAIL"
    assert result.findings[0].location == "notes.txt:2"


def test_rp008_ignores_a_markdown_underline_of_equals_signs(make_repo, conflict):
    body = f"Title\n{conflict.mid}\n\ntext\n"
    assert one(make_repo({"doc.rst": body}), "RP008").status == "PASS"


def test_rp008_start_marker_without_an_end_is_not_reported(conflict):
    assert preflight.find_conflict_markers(f"{conflict.start}\nonly half\n") == []


def test_rp008_works_outside_git(make_repo, conflict):
    body = f"{conflict.start}\na\n{conflict.mid}\nb\n{conflict.end}\n"
    assert one(make_repo({"x.txt": body}, use_git=False), "RP008").status == "FAIL"


# --- RP009 README freshness ---------------------------------------------------------------


def _change_code_on_a_branch(root, git_cmd, readme=False):
    git_cmd(root, "checkout", "-q", "-b", "feature")
    write_files(root, {"app.py": "def add(a: int, b: int) -> int:\n    return b + a\n"})
    if readme:
        write_files(root, {"README.md": "# clean\n\nRun `app.py` to add two numbers.\n"})
    git_cmd(root, "add", "-A")
    git_cmd(root, "commit", "-q", "-m", "change")


def test_rp009_code_changed_but_readme_not_is_a_warning(make_repo, git_cmd):
    root = make_repo()
    _change_code_on_a_branch(root, git_cmd)
    report = run(root, "RP009")
    result = report.results[8]
    assert (result.errors, result.warnings) == (0, 1)
    assert result.findings[0].detail == ["app.py"]
    assert report.verdict == "PASS"


def test_rp009_readme_changed_too_passes(make_repo, git_cmd):
    root = make_repo()
    _change_code_on_a_branch(root, git_cmd, readme=True)
    assert one(root, "RP009").status == "PASS"


def test_rp009_uncommitted_code_change_counts(make_repo):
    root = make_repo()
    write_files(root, {"app.py": "def add(a: int, b: int) -> int:\n    return b + a\n"})
    assert one(root, "RP009").status == "WARN"


def test_rp009_test_only_changes_do_not_need_a_readme(make_repo, git_cmd):
    root = make_repo()
    git_cmd(root, "checkout", "-q", "-b", "feature")
    write_files(root, {"tests/test_app.py": "def test_ok() -> None:\n    assert True\n"})
    assert one(root, "RP009").status == "PASS"


def test_rp009_skipped_without_a_base_ref_or_git(make_repo):
    assert one(make_repo(branch="trunk"), "RP009").skipped == "no base ref"
    assert one(make_repo(use_git=False), "RP009").skipped == "not a git repo"
    assert one(make_repo({"README.md": None}), "RP009").skipped == "no README"


# --- RP010 README references --------------------------------------------------------------


def test_rp010_missing_file_reference_is_an_error(make_repo):
    root = make_repo(
        {"README.md": "# x\n\nRun `scripts/missing.py` and see [guide](docs/guide.md).\n"}
    )
    result = one(root, "RP010")
    assert result.status == "FAIL"
    assert [f.location for f in result.findings] == ["README.md:3", "README.md:3"]
    assert any("scripts/missing.py" in m for m in messages(result))
    assert any("docs/guide.md" in m for m in messages(result))


def test_rp010_existing_references_pass(make_repo):
    root = make_repo(
        {
            "README.md": "# x\n\n`scripts/real.py`, [d](docs/guide.md), `app.py`, `real.py`\n",
            "scripts/real.py": "",
            "docs/guide.md": "",
        }
    )
    assert one(root, "RP010").status == "PASS"


def test_rp010_gitignored_generated_files_are_not_errors(make_repo):
    root = make_repo(
        {"README.md": "# x\n\nThe run log is `logs/runs.log`.\n", ".gitignore": "logs/\n"}
    )
    assert one(root, "RP010").status == "PASS"


def test_rp010_no_readme_is_skipped(make_repo):
    assert one(make_repo({"README.md": None}), "RP010").skipped == "no README"


README_SAMPLE = """\
# Title

Link text is display only: [`references/rules.md`](skills/x/references/rules.md).
Inline: `scripts/run.py`, `pyproject.toml`, `owner/repo`, `<name>.py`, `skills/*/a.py`.
URL `https://example.com/a/b.py` and domain `github.com/me/repo` and `~/.claude/x.py`.
Shell `.venv/bin/python tool.py --flag` and `$HOME/a.py`.

```bash
python3 skills/x/run.py --help
ln -s "$PWD/skills/x" ~/.claude/skills/x
.venv/bin/python -m pytest
```
"""


def test_readme_ref_extraction():
    refs = {path for _line, path, _strict in preflight.readme_refs(README_SAMPLE)}
    assert refs == {
        "skills/x/references/rules.md",
        "scripts/run.py",
        "pyproject.toml",
        "owner/repo",  # collected, but only checked when `owner/` exists as a folder
        "tool.py",
        "skills/x/run.py",
    }


def test_rp010_owner_repo_is_not_mistaken_for_a_file(make_repo):
    assert (
        one(make_repo({"README.md": "Install `madeleinekirk/mad-skills` now.\n"}), "RP010").status
        == "PASS"
    )


# --- tool lookup --------------------------------------------------------------------------


def test_resolve_tool_prefers_the_repo_venv(make_repo):
    root = make_repo()
    stub = root / ".venv" / "bin" / "mytool"
    write_exe(stub, "exit 0\n")
    assert preflight.resolve_tool("mytool", root) == [str(stub)]
    assert preflight.resolve_tool("definitely-not-a-tool-xyz", root) is None


# --- report, flags, exit codes ------------------------------------------------------------


@needs_ruff
def test_markdown_report_layout(make_repo):
    root = make_repo({"app.py": "import os\n"})
    text = preflight.render_markdown(run(root, "RP001", "RP006"))
    assert text.startswith("# repo-preflight report")
    assert "Overall: **FAIL**" in text
    assert "| RP001 | ruff check | FAIL | 1 | 0 |" in text
    assert "## RP001 ruff check: FAIL" in text
    assert "- error: ruff check found 1 violation(s)" in text
    assert "- pass: no file over 5 MB" in text
    assert "SKIPPED (excluded by flags)" in text


def test_json_report_is_valid(make_repo):
    data = json.loads(preflight.render_json(run(make_repo(), "RP006", "RP008")))
    assert data["result"] == "PASS" and data["errors"] == 0
    assert [c["id"] for c in data["checks"]] == list(preflight.CHECKS)
    assert {c["id"]: c["skipped"] for c in data["checks"]}["RP001"] == "excluded by flags"


def test_a_crashing_check_is_reported_and_does_not_hide_the_others(make_repo, monkeypatch):
    def boom(ctx):
        raise RuntimeError("kaput")

    monkeypatch.setitem(preflight.CHECKS, "RP006", boom)
    report = run(make_repo(), "RP006", "RP008")
    assert "internal error: RuntimeError: kaput" in messages(report.results[5])
    assert report.verdict == "FAIL"
    assert report.results[7].status == "PASS"


def test_main_exit_codes_and_flags(make_repo, capsys, conflict):
    clean = make_repo()
    assert preflight.main(["--root", str(clean), "--only", "RP006,RP008", "--no-log"]) == 0
    assert "Overall: **PASS**" in capsys.readouterr().out
    broken = make_repo({"n.txt": f"{conflict.start}\na\n{conflict.mid}\nb\n{conflict.end}\n"})
    assert preflight.main(["--root", str(broken), "--only", "rp008", "--no-log"]) == 1
    assert (
        preflight.main(["--root", str(broken), "--skip", "RP008", "--only", "RP008", "--no-log"])
        == 0
    )
    capsys.readouterr()
    assert preflight.main(["--root", str(broken), "--only", "RP008", "--json", "--no-log"]) == 1
    assert json.loads(capsys.readouterr().out)["result"] == "FAIL"


def test_main_usage_errors_exit_2(make_repo, tmp_path, capsys):
    with pytest.raises(SystemExit) as unknown:
        preflight.main(["--only", "RP999"])
    assert unknown.value.code == 2
    assert "unknown check ID" in capsys.readouterr().err
    assert preflight.main(["--root", str(tmp_path / "nope")]) == 2


def test_run_log_line_is_appended_and_has_no_findings(make_repo, tmp_path, fake):
    log = tmp_path / "runs.log"
    root = make_repo({"config.py": f'KEY = "{fake.anthropic}"\n'})
    args = ["--root", str(root), "--only", "RP005,RP006", "--log-file", str(log)]
    assert preflight.main(args) == 1
    assert preflight.main(args) == 1
    lines = log.read_text().splitlines()
    assert len(lines) == 2
    assert re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ root=repo1 errors=1 warnings=0 skipped=8 "
        r"ran=RP005,RP006 result=FAIL",
        lines[0],
    )
    assert fake.anthropic not in log.read_text()


def test_no_log_flag_writes_nothing(make_repo, tmp_path):
    log = tmp_path / "runs.log"
    preflight.main(
        ["--root", str(make_repo()), "--only", "RP006", "--no-log", "--log-file", str(log)]
    )
    assert not log.exists()


def test_default_log_file_is_next_to_skill_md():
    default = preflight.build_parser().get_default("log_file")
    assert default == REPO_ROOT / "skills" / "repo-preflight" / "runs.log"


def test_cli_runs_standalone_and_help_works(make_repo, conflict):
    help_proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True, check=False
    )
    assert help_proc.returncode == 0
    for flag in ("--root", "--json", "--only", "--skip", "--no-log"):
        assert flag in help_proc.stdout
    root = make_repo({"n.txt": f"{conflict.start}\na\n{conflict.mid}\nb\n{conflict.end}\n"})
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root), "--only", "RP008", "--no-log"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    assert "n.txt:1" in proc.stdout
