from __future__ import annotations

import copy

import pytest
from conftest import read_json

import compare_baseline as cb
from _results import ResultsError


def results(**metrics: float) -> dict:
    """One task called t; metric names with __lower suffix are lower-is-better."""
    lower = [m.removesuffix("__lower") for m in metrics if m.endswith("__lower")]
    return {
        "schema_version": 1,
        "lower_is_better": lower,
        "tasks": {"t": {"metrics": {m.removesuffix("__lower"): v for m, v in metrics.items()}}},
    }


@pytest.mark.parametrize(
    ("baseline", "current", "status"),
    [
        (90.0, 90.0, "ok"),
        (90.0, 91.0, "improved"),
        (90.0, 88.5, "ok"),
        (90.0, 88.0, "ok"),  # exactly the threshold passes
        (90.0, 87.99, "regression"),
        (90.0, None, "missing"),
        (None, 90.0, "new"),
    ],
)
def test_classify_higher_is_better(baseline, current, status):
    assert cb.classify(baseline, current, 2.0, lower_is_better=False) == status


@pytest.mark.parametrize(
    ("baseline", "current", "status"),
    [(10.0, 12.0, "ok"), (10.0, 12.01, "regression"), (10.0, 7.0, "improved")],
)
def test_classify_lower_is_better(baseline, current, status):
    assert cb.classify(baseline, current, 2.0, lower_is_better=True) == status


def test_float_noise_at_threshold_does_not_regress():
    assert cb.classify(0.3 + 90.0, 90.3 - 2.0 + 0.0000001, 2.0, False) == "ok"


def test_compare_flags_only_the_regressed_metric():
    cmp = cb.compare(results(a=80.0, b=70.0), results(a=85.0, b=70.5))
    by_metric = {r.metric: r.status for r in cmp.rows}
    assert by_metric == {"a": "regression", "b": "ok"}
    assert not cmp.passed


def test_lower_is_better_from_either_file():
    cmp = cb.compare(results(err=14.0), results(err__lower=10.0))
    assert cmp.rows[0].status == "regression"
    assert cmp.rows[0].lower_is_better


def test_overrides_task_metric_beats_metric_beats_default():
    cur, base = results(a=85.0), results(a=90.0)
    assert not cb.compare(cur, base).passed
    assert cb.compare(cur, base, overrides={"a": 5.0}).passed
    assert not cb.compare(cur, base, overrides={"a": 5.0, "t.a": 1.0}).passed
    assert cb.compare(cur, base, threshold=6.0).passed


def test_missing_metric_fails_unless_allowed():
    base, cur = results(a=90.0, b=80.0), results(a=90.0)
    assert not cb.compare(cur, base).passed
    assert cb.compare(cur, base, allow_missing=True).passed


def test_missing_task_counts_as_missing():
    base = results(a=90.0)
    cur = copy.deepcopy(base)
    cur["tasks"] = {"other": {"metrics": {"a": 90.0}}}
    statuses = {(r.task, r.status) for r in cb.compare(cur, base).rows}
    assert statuses == {("t", "missing"), ("other", "new")}


def test_parse_metric_thresholds():
    assert cb.parse_metric_thresholds(["a=1.5", "t.b=0"]) == {"a": 1.5, "t.b": 0.0}
    for bad in ["a", "=1", "a=x", "a=-1"]:
        with pytest.raises(ResultsError):
            cb.parse_metric_thresholds([bad])


# End-to-end through the CLI with the example files


def test_help(run_script):
    proc = run_script("compare_baseline.py", "--help")
    assert proc.returncode == 0
    assert "--update-baseline" in proc.stdout


def test_identical_run_passes(run_script, make_results, baseline):
    proc = run_script("compare_baseline.py", "--results", make_results(), "--baseline", baseline)
    assert proc.returncode == 0, proc.stderr
    assert "**Verdict: PASS**" in proc.stdout
    assert proc.stdout.strip().endswith("RESULT: PASS (0 failing metrics)")


def test_small_dip_passes_and_regression_fails(run_script, make_results, baseline, tmp_path):
    ok = run_script("compare_baseline.py", "--results", make_results(-1.5), "--baseline", baseline)
    assert ok.returncode == 0

    report = tmp_path / "report.md"
    bad = run_script(
        "compare_baseline.py", "--results", make_results(-3, "bad.json"), "--baseline", baseline,
        "--report", report,
    )  # fmt: skip
    assert bad.returncode == 1
    assert bad.stdout.strip().endswith("RESULT: FAIL (6 failing metrics)")
    text = report.read_text()
    assert "**Verdict: FAIL**" in text
    assert "| **accuracy** | **85.51** | **82.51** | **-3.00** | **2** | **REGRESSION** |" in text
    assert "hallucination_rate (lower is better)" in text
    assert "## Metrics per task" in text and "### ticket_triage" in text


def test_metric_threshold_override_rescues_run(run_script, make_results, baseline):
    proc = run_script(
        "compare_baseline.py", "--results", make_results(-3), "--baseline", baseline,
        "--threshold", "3",
    )  # fmt: skip
    assert proc.returncode == 0


def test_mock_banner_in_report(run_script, make_results, baseline):
    proc = run_script("compare_baseline.py", "--results", make_results(), "--baseline", baseline)
    assert "Mock run" in proc.stdout


def test_missing_baseline_file_is_exit_2(run_script, make_results, tmp_path):
    proc = run_script(
        "compare_baseline.py", "--results", make_results(), "--baseline", tmp_path / "none.json"
    )
    assert proc.returncode == 2
    assert "file not found" in proc.stderr


def test_malformed_results_is_exit_2(run_script, baseline, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text('{"schema_version": 1, "tasks": {"t": {"metrics": {"a": "high"}}}}')
    proc = run_script("compare_baseline.py", "--results", bad, "--baseline", baseline)
    assert proc.returncode == 2
    assert "t.a" in proc.stderr


def test_update_baseline_writes_new_baseline_without_comparing(run_script, make_results, tmp_path):
    target = tmp_path / "new_baseline.json"
    proc = run_script(
        "compare_baseline.py", "--results", make_results(-5), "--baseline", target,
        "--update-baseline",
    )  # fmt: skip
    assert proc.returncode == 0
    saved = read_json(target)
    assert "updated_at" in saved["baseline"]
    # The new baseline is now what a fresh identical run compares against.
    again = run_script(
        "compare_baseline.py", "--results", make_results(-5, "again.json"), "--baseline", target
    )
    assert again.returncode == 0


def test_compare_never_modifies_baseline(run_script, make_results, baseline):
    before = baseline.read_bytes()
    run_script("compare_baseline.py", "--results", make_results(-9), "--baseline", baseline)
    assert baseline.read_bytes() == before
