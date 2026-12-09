"""Tests for skills/repo-preflight/scripts/scan_secrets.py using throwaway fixture repos."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest
import scan_secrets
from conftest import PREFLIGHT_SCRIPTS, REPO_ROOT, git, write_exe, write_files

SCRIPT = PREFLIGHT_SCRIPTS / "scan_secrets.py"


def cli(*args: str, cwd=None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args], capture_output=True, text=True, cwd=cwd, check=False
    )


# --- masking and rules --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("secret", "expected"),
    [
        ("", ""),
        ("abcd", "****"),
        ("abcde", "*bcde"),
        ("x" * 20, "*" * 12 + "xxxx"),
    ],
)
def test_mask_keeps_only_the_last_four(secret, expected):
    assert scan_secrets.mask(secret) == expected


@pytest.mark.parametrize(
    ("rule", "attr"),
    [
        ("anthropic-api-key", "anthropic"),
        ("openai-api-key", "openai"),
        ("aws-access-key-id", "aws_key"),
        ("github-token", "github"),
    ],
)
def test_token_rules_detect_and_mask(rule, attr, fake):
    secret = getattr(fake, attr)
    findings = scan_secrets.scan_text("app.py", f'KEY = "{secret}"\n')
    assert [f.rule for f in findings] == [rule]
    assert findings[0].line == 1
    assert findings[0].masked.endswith(secret[-4:])
    assert secret not in findings[0].masked
    assert set(findings[0].masked[:-4]) == {"*"}


def test_aws_secret_access_key_assignment(fake):
    line = f"aws_secret_access_key = {fake.aws_secret}\n"
    (finding,) = scan_secrets.scan_text("cfg.ini", line)
    assert finding.rule == "aws-secret-access-key"
    assert finding.masked.endswith(fake.aws_secret[-4:])
    assert fake.aws_secret not in finding.masked


def test_private_key_header_is_reported_without_a_value(fake):
    (finding,) = scan_secrets.scan_text("id_rsa", fake.private_key_header + "\nMIIE...\n")
    assert finding.rule == "private-key"
    assert "BEGIN" not in finding.masked


def test_anthropic_key_is_not_double_reported_as_openai(fake):
    findings = scan_secrets.scan_text("a.py", fake.anthropic + "\n")
    assert [f.rule for f in findings] == ["anthropic-api-key"]


@pytest.mark.parametrize(
    "line",
    [
        "task-based-planning-with-hyphens-and-lowercase-words-only\n",
        "sk-short\n",
        "AKIA is a prefix but this is not a key\n",
        'print("hello world")\n',
        "see the ghp_ prefix docs\n",
    ],
)
def test_ordinary_text_is_not_flagged(line):
    assert scan_secrets.scan_text("a.py", line) == []


def test_marker_suppresses_but_keeps_the_finding(fake):
    line = f'KEY = "{fake.anthropic}"  # {fake.marker}\n'
    (finding,) = scan_secrets.scan_text("a.py", line)
    assert finding.suppressed is True


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (".env", True),
        ("sub/.env", True),
        (".env.production", True),
        (".env.example", False),
        (".env.sample", False),
        ("env.py", False),
    ],
)
def test_is_env_file(path, expected):
    assert scan_secrets.is_env_file(path) is expected


# --- repo scans ---------------------------------------------------------------------------


def test_all_scans_tracked_files_and_flags_env(make_repo, fake):
    root = make_repo({"config.py": f'KEY = "{fake.anthropic}"\n', ".env": "A=1\n"}, force_add=True)
    result = scan_secrets.scan(root, "all", engine="builtin")
    assert {(f.rule, f.path) for f in result.active} == {
        ("anthropic-api-key", "config.py"),
        ("env-file", ".env"),
    }
    assert result.engine == "builtin"


def test_untracked_files_are_not_scanned(make_repo, fake):
    root = make_repo()
    write_files(root, {"new.py": f'KEY = "{fake.anthropic}"\n'})
    assert scan_secrets.scan(root, "all", engine="builtin").active == []


def test_staged_reads_the_index_not_the_working_tree(make_repo, fake):
    root = make_repo()
    write_files(root, {"app.py": f'KEY = "{fake.github}"\n'})
    git(root, "add", "app.py")
    write_files(root, {"app.py": "KEY = None\n"})  # working tree is clean, the index is not
    assert scan_secrets.scan(root, "all", engine="builtin").active == []
    staged = scan_secrets.scan(root, "staged", engine="builtin")
    assert [f.rule for f in staged.active] == ["github-token"]


def test_non_git_directory_is_walked_with_all_but_staged_needs_git(make_repo, fake):
    root = make_repo({"cfg.py": f'KEY = "{fake.anthropic}"\n'}, use_git=False)
    assert len(scan_secrets.scan(root, "all", engine="builtin").active) == 1
    with pytest.raises(scan_secrets.ScanError):
        scan_secrets.scan(root, "staged", engine="builtin")


def test_binary_files_are_not_content_scanned(make_repo, fake):
    root = make_repo({"blob.bin": b"\0" + fake.anthropic.encode()})
    assert scan_secrets.scan(root, "all", engine="builtin").active == []


# --- gitleaks engine (a stub binary stands in for the real one) ---------------------------

STUB = """while [ $# -gt 0 ]; do
  case "$1" in
    --report-path) shift; out="$1" ;;
    --source) shift; src="$1" ;;
  esac
  shift
done
printf '[{"RuleID":"stub-rule","File":"%s/app.py","StartLine":1,"Secret":"%s"}]' \\
  "$src" "SECRET" > "$out"
"""


def test_gitleaks_is_used_when_installed_and_its_secret_is_masked(
    make_repo, fake, tmp_path, monkeypatch
):
    write_exe(tmp_path / "bin" / "gitleaks", STUB.replace("SECRET", fake.openai))
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:/usr/bin:/bin")
    root = make_repo({"app.py": "x = 1\n"})
    result = scan_secrets.scan(root, "all")
    assert result.engine == "gitleaks"
    (finding,) = result.active
    assert finding.rule == "stub-rule"
    assert fake.openai not in finding.masked
    assert finding.masked.endswith(fake.openai[-4:])


def test_gitleaks_findings_honour_the_allow_marker(make_repo, fake, tmp_path, monkeypatch):
    write_exe(tmp_path / "bin" / "gitleaks", STUB.replace("SECRET", fake.openai))
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:/usr/bin:/bin")
    root = make_repo({"app.py": f"x = 1  # {fake.marker}\n"})
    result = scan_secrets.scan(root, "all")
    assert result.active == []
    assert len(result.suppressed) == 1


def test_a_failing_gitleaks_falls_back_to_the_builtin_scanner(
    make_repo, fake, tmp_path, monkeypatch
):
    write_exe(tmp_path / "bin" / "gitleaks", "echo boom >&2\nexit 3\n")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:/usr/bin:/bin")
    root = make_repo({"app.py": f'KEY = "{fake.anthropic}"\n'})
    result = scan_secrets.scan(root, "all")
    assert result.engine == "builtin"
    assert result.note and "built-in" in result.note
    assert [f.rule for f in result.active] == ["anthropic-api-key"]


def test_explicit_gitleaks_engine_without_the_binary_is_an_error(make_repo, monkeypatch, tmp_path):
    root = make_repo()
    monkeypatch.setenv("PATH", str(tmp_path))  # no gitleaks (and no git) on PATH
    with pytest.raises(scan_secrets.ScanError):
        scan_secrets.scan(root, "all", engine="gitleaks")


# --- CLI ----------------------------------------------------------------------------------


def test_cli_exits_1_and_never_prints_the_full_secret(make_repo, fake):
    root = make_repo({"cfg.py": f'KEY = "{fake.anthropic}"\n'})
    proc = cli("--all", "--root", str(root), "--engine", "builtin")
    assert proc.returncode == 1
    assert fake.anthropic not in proc.stdout + proc.stderr
    assert fake.anthropic[-4:] in proc.stdout
    assert "cfg.py:1" in proc.stdout


def test_cli_json_is_masked_and_lists_suppressed_separately(make_repo, fake):
    files = {
        "a.py": f'KEY = "{fake.anthropic}"\n',
        "b.py": f'KEY = "{fake.github}"  # {fake.marker}\n',
    }
    root = make_repo(files)
    proc = cli("--all", "--root", str(root), "--json", "--engine", "builtin")
    data = json.loads(proc.stdout)
    assert [f["path"] for f in data["findings"]] == ["a.py"]
    assert [f["path"] for f in data["suppressed"]] == ["b.py"]
    assert fake.anthropic not in proc.stdout and fake.github not in proc.stdout


def test_cli_suppressed_only_passes_but_is_listed(make_repo, fake):
    root = make_repo({"b.py": f'KEY = "{fake.github}"  # {fake.marker}\n'})
    proc = cli("--root", str(root), "--engine", "builtin")
    assert proc.returncode == 0
    assert "allowed (1 suppressed)" in proc.stdout


def test_cli_clean_repo_exits_0(make_repo):
    proc = cli("--staged", "--root", str(make_repo()))
    assert proc.returncode == 0
    assert "0 finding(s)" in proc.stdout


def test_cli_usage_errors_exit_2(make_repo, tmp_path):
    assert cli("--root", str(tmp_path / "nope")).returncode == 2
    assert cli("--staged", "--root", str(make_repo(use_git=False))).returncode == 2
    assert cli("--staged", "--all").returncode == 2


def test_cli_help():
    proc = cli("--help")
    assert proc.returncode == 0
    assert "--staged" in proc.stdout and "--all" in proc.stdout


# --- this repo's own files ----------------------------------------------------------------


def test_this_repos_fixtures_and_docs_do_not_trip_the_scanner():
    """Tests and skill files hold no complete fake secret (see conftest.py and checks.md).

    Scans the files on disk, so it holds before they are committed. Anything deliberately
    suppressed with the inline marker is allowed but must be counted, not hidden.
    """
    leaks = []
    for folder in ("tests", "skills/repo-preflight"):
        for path in (REPO_ROOT / folder).rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts or path.suffix in {".pyc", ".log"}:
                continue
            rel = path.relative_to(REPO_ROOT).as_posix()
            findings = scan_secrets.scan_text(rel, path.read_text("utf-8", "replace"))
            leaks += [f.location for f in findings if not f.suppressed]
    assert leaks == []


def test_scanning_this_repo_through_git_finds_nothing():
    if not scan_secrets.is_git_repo(REPO_ROOT):
        pytest.skip("not running inside a git checkout")
    result = scan_secrets.scan(REPO_ROOT, "all", engine="builtin")
    assert [f.location for f in result.active] == []
