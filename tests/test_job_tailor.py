"""Tests for the job-tailor scripts. Fictional profile and postings only; nothing here reads or
writes the real ~/.config/job-tailor or ~/Documents/job-applications (every path is a tmp_path
or an explicit fixture path)."""

from __future__ import annotations

import csv
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL = REPO_ROOT / "skills" / "job-tailor"
sys.path.insert(0, str(SKILL / "scripts"))

import _common  # noqa: E402
import check_provenance as cp  # noqa: E402
import keyword_coverage as kc  # noqa: E402
import tracker  # noqa: E402

FIXTURES = REPO_ROOT / "tests" / "fixtures" / "job_tailor"
PROFILE = SKILL / "references" / "profile-template.md"  # the fictional Alex Rivera
POSTING = FIXTURES / "posting.md"


def run_prov(case: str | None, *extra: str, capsys: pytest.CaptureFixture[str]) -> tuple[int, dict]:
    argv = ["--profile", str(PROFILE), "--json", *extra]
    if case:
        argv += ["--dir", str(FIXTURES / case)]
    code = cp.main(argv)
    return code, json.loads(capsys.readouterr().out)


def keys(data: dict, severity: str, file: str | None = None) -> set[tuple[str, str]]:
    return {
        (f["kind"], f["text"])
        for f in data["findings"]
        if f["severity"] == severity and (file is None or f["file"] == file)
    }


# --- provenance: the three cases -----------------------------------------------------------


def test_good_with_posting_passes_and_letter_names_company(capsys):
    code, data = run_prov("good", "--posting", str(POSTING), capsys=capsys)
    assert code == 0 and data["ok"]
    assert keys(data, "error") == set() and keys(data, "warning") == set()
    # naming the target company in the letter is reported, as info, not hidden
    assert ("employer", "Zephyr Robotics Inc") in keys(data, "info", "cover-letter.md")
    assert ("number", "5+") in keys(data, "info", "cover-letter.md")
    assert data["verified"] > 20


def test_posting_only_items_in_bullets_are_warnings_not_errors(capsys):
    code, data = run_prov("posting_in_bullets", "--posting", str(POSTING), capsys=capsys)
    assert code == 0  # warnings do not fail
    warned = keys(data, "warning", "resume-bullets.md")
    assert {("employer", "Zephyr Robotics Inc"), ("number", "5+"), ("name", "Kafka")} <= warned
    assert keys(data, "error") == set()


def test_items_in_neither_profile_nor_posting_are_errors(capsys):
    code, data = run_prov("invented", "--posting", str(POSTING), capsys=capsys)
    assert code == 1 and not data["ok"]
    assert keys(data, "error") == {
        ("number", "73%"),
        ("number", "40"),
        ("number", "2019"),
        ("date", "jan 2015"),
        ("date", "dec 2016"),
        ("employer", "Globex Industries"),
        ("school", "Harborview University"),
    }


def test_without_posting_company_name_is_an_error(capsys):
    code, data = run_prov("good", capsys=capsys)
    assert code == 1
    assert ("employer", "Zephyr Robotics Inc") in keys(data, "error", "cover-letter.md")


def test_profile_items_never_listed(capsys):
    _, data = run_prov("good", "--posting", str(POSTING), capsys=capsys)
    listed = {f["text"] for f in data["findings"]}
    assert not listed & {
        "Brightwater Analytics",
        "mar 2021",
        "12",
        "45",
        "Lakeshore State University",
    }


def test_gap_section_of_profile_does_not_vouch_for_a_tool(tmp_path, capsys):
    # the template lists Kafka under "Not in my background": it must not count as evidence
    bullets = tmp_path / "b.md"
    bullets.write_text("- Ran Kafka clusters for 12 source systems.\n" * 5, encoding="utf-8")
    code = cp.main(["--profile", str(PROFILE), "--bullets", str(bullets), "--json"])
    data = json.loads(capsys.readouterr().out)
    assert code == 1
    assert ("name", "Kafka") in keys(data, "error")


def test_comment_in_profile_does_not_vouch(tmp_path, capsys):
    profile = tmp_path / "p.md"
    profile.write_text("<!-- Globex Industries 73% -->\n## Experience\n- Built reports.\n")
    bullets = tmp_path / "b.md"
    bullets.write_text("- Cut costs 73% at Globex Industries.\n" * 5, encoding="utf-8")
    assert cp.main(["--profile", str(profile), "--bullets", str(bullets), "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert ("number", "73%") in keys(data, "error")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("I worked there since March 2021.", {("date", "mar 2021")}),
        ("Cut load time by 90%.", {("number", "90%")}),
        ("Grew revenue to $1,200,000.", {("number", "1200000")}),
        ("Sped it up 3x.", {("number", "3x")}),
    ],
)
def test_extractors(text, expected):
    dates, rest = cp.extract_dates(text)
    found = {("date", d) for d in dates} | {("number", n) for _, n in cp.extract_numbers(rest)}
    assert found == expected


def test_sentence_start_verb_is_not_an_employer(tmp_path, capsys):
    bullets = tmp_path / "b.md"
    bullets.write_text("- Delivered Python tooling. Mentored 2 analysts.\n" * 5, encoding="utf-8")
    assert cp.main(["--profile", str(PROFILE), "--bullets", str(bullets)]) == 0
    capsys.readouterr()


# --- provenance: length limits and usage ---------------------------------------------------


def test_long_letter_and_wrong_bullet_count_are_errors(tmp_path, capsys):
    letter = tmp_path / "l.md"
    letter.write_text("word " * 360, encoding="utf-8")
    bullets = tmp_path / "b.md"
    bullets.write_text("- Built Python tools.\n- Wrote SQL.\n", encoding="utf-8")
    code = cp.main(
        ["--profile", str(PROFILE), "--letter", str(letter), "--bullets", str(bullets), "--json"]
    )
    data = json.loads(capsys.readouterr().out)
    assert code == 1
    assert keys(data, "error") == {
        ("length", "360 words, want under 350"),
        ("length", "2 bullets, want 5 to 8"),
    }


def test_missing_profile_is_usage_error(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        cp.main(["--profile", str(tmp_path / "nope.md"), "--dir", str(FIXTURES / "good")])
    assert exc.value.code == 2
    assert "cannot read profile" in capsys.readouterr().err


def test_no_outputs_given_is_usage_error():
    with pytest.raises(SystemExit) as exc:
        cp.main(["--profile", str(PROFILE)])
    assert exc.value.code == 2


def test_default_profile_path_honours_env(monkeypatch, tmp_path):
    monkeypatch.setenv("JOB_TAILOR_PROFILE", str(tmp_path / "mine.md"))
    assert _common.default_profile_path() == tmp_path / "mine.md"
    monkeypatch.delenv("JOB_TAILOR_PROFILE")
    assert _common.default_profile_path() == Path.home() / ".config" / "job-tailor" / "profile.md"


# --- keyword coverage ----------------------------------------------------------------------


def test_keyword_coverage_statuses(capsys):
    code = kc.main(
        [
            "--posting",
            str(POSTING),
            "--profile",
            str(PROFILE),
            "--dir",
            str(FIXTURES / "good"),
            "--json",
        ]
    )
    assert code == 0
    rows = {r["keyword"]: r for r in json.loads(capsys.readouterr().out)["rows"]}
    assert rows["airflow"]["status"] == "covered"
    # the letter names Kafka and Terraform as gaps: mentioned, and not in the profile
    # (the profile's "not in my background" section must not count as evidence)
    assert rows["kafka"]["status"] == "mentioned" and not rows["kafka"]["profile"]
    assert rows["terraform"]["status"] == "mentioned"
    assert rows["pipelines"]["status"] == "covered"  # stemming: pipelines vs pipeline
    assert rows["telemetry"]["status"] == "gap"
    assert not any(r["keyword"] in {"the", "and", "experience"} for r in rows.values())


def test_keyword_unused_when_in_profile_only(tmp_path, capsys):
    bullets = tmp_path / "b.md"
    bullets.write_text("- Built Python tools.\n", encoding="utf-8")
    kc.main(
        ["--posting", str(POSTING), "--profile", str(PROFILE), "--bullets", str(bullets), "--json"]
    )
    rows = {r["keyword"]: r for r in json.loads(capsys.readouterr().out)["rows"]}
    assert rows["snowflake"]["status"] == "unused"
    assert rows["python"]["status"] == "covered"


def test_keyword_out_written_and_refused_in_repo(tmp_path, capsys):
    out = tmp_path / "deep" / "keywords.md"
    base = ["--posting", str(POSTING), "--profile", str(PROFILE), "--dir", str(FIXTURES / "good")]
    assert kc.main([*base, "--out", str(out)]) == 0
    assert out.read_text(encoding="utf-8").startswith("# Keywords")
    capsys.readouterr()
    with pytest.raises(SystemExit) as exc:
        kc.main([*base, "--out", str(REPO_ROOT / "keywords.md")])
    assert exc.value.code == 2
    assert not (REPO_ROOT / "keywords.md").exists()


# --- tracker -------------------------------------------------------------------------------


def test_outdir_slug_and_append_only_tracker(tmp_path, capsys):
    assert (
        tracker.main(
            [
                "outdir",
                "--root",
                str(tmp_path),
                "--company",
                "Zephyr Robotics Inc",
                "--role",
                "Data Platform Engineer",
            ]
        )
        == 0
    )
    made = Path(capsys.readouterr().out.strip())
    assert made == tmp_path / "zephyr-robotics-inc-data-platform-engineer" and made.is_dir()
    for fit in ("strong", "partial"):
        assert (
            tracker.main(
                [
                    "add",
                    "--root",
                    str(tmp_path),
                    "--company",
                    "Zephyr",
                    "--role",
                    "=SUM(A1)",
                    "--fit",
                    fit,
                    "--date",
                    "2026-12-09",
                ]
            )
            == 0
        )
    capsys.readouterr()
    rows = list(csv.reader((tmp_path / "tracker.csv").open(encoding="utf-8")))
    assert rows[0] == ["date", "company", "role", "link", "fit", "status"]
    assert len(rows) == 3  # header once, two appended rows
    assert rows[1] == ["2026-12-09", "Zephyr", "'=SUM(A1)", "", "strong", "drafted"]


def test_tracker_refuses_root_inside_git_repo(capsys):
    with pytest.raises(SystemExit) as exc:
        tracker.main(
            [
                "add",
                "--root",
                str(REPO_ROOT / "out"),
                "--company",
                "X",
                "--role",
                "Y",
                "--fit",
                "weak",
            ]
        )
    assert exc.value.code == 2
    assert not (REPO_ROOT / "out").exists()


def test_tracker_rejects_unknown_fit_level(tmp_path):
    with pytest.raises(SystemExit) as exc:
        tracker.main(
            ["add", "--root", str(tmp_path), "--company", "X", "--role", "Y", "--fit", "great"]
        )
    assert exc.value.code == 2


def test_tracker_default_root_uses_env(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("JOB_TAILOR_OUT", str(tmp_path / "apps"))
    tracker.main(
        ["add", "--company", "A", "--role", "B", "--fit", "partial", "--link", "https://x.test/1"]
    )
    capsys.readouterr()
    assert (tmp_path / "apps" / "tracker.csv").exists()


# --- repo hygiene --------------------------------------------------------------------------


@pytest.mark.parametrize("script", ["check_provenance", "keyword_coverage", "tracker"])
def test_help_runs(script):
    proc = subprocess.run(
        [sys.executable, str(SKILL / "scripts" / f"{script}.py"), "--help"],
        capture_output=True, text=True, timeout=30, check=False,
    )  # fmt: skip
    assert proc.returncode == 0 and "usage:" in proc.stdout


def test_template_and_fixtures_are_fictional():
    text = PROFILE.read_text(encoding="utf-8") + POSTING.read_text(encoding="utf-8")
    assert "FICTIONAL" in text and "example.com" in text and "555-0100" in text


def test_scripts_do_not_write_into_the_repo(tmp_path):
    before = {p for p in REPO_ROOT.rglob("*") if ".git" not in p.parts and ".venv" not in p.parts}
    shutil.copytree(FIXTURES, tmp_path / "f")
    cp.main(["--profile", str(PROFILE), "--dir", str(tmp_path / "f" / "good")])
    after = {p for p in REPO_ROOT.rglob("*") if ".git" not in p.parts and ".venv" not in p.parts}
    assert {p for p in after - before if "__pycache__" not in p.parts} == set()
