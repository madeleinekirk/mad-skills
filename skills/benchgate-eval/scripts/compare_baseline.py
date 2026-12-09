#!/usr/bin/env python3
"""Compare raw BenchGate results to a saved baseline and flag regressions.

A metric regresses when it is worse than the baseline by MORE than its threshold, in
absolute points on the 0-100 scale (default 2.0). Metrics listed in `lower_is_better`
(for example error or hallucination rates) regress when they go UP.

Exit codes: 0 pass, 1 regression (or missing metric), 2 bad input or usage.

With --update-baseline the results file is saved as the new baseline instead of being
compared. Only do that after the user has confirmed.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _results import ResultsError, load_results, save_json  # noqa: E402

DEFAULT_THRESHOLD = 2.0
EPSILON = 1e-6  # absorbs float noise so a drop of exactly the threshold passes


@dataclass(frozen=True)
class Row:
    task: str
    metric: str
    baseline: float | None
    current: float | None
    threshold: float
    lower_is_better: bool
    status: str  # ok | improved | regression | missing | new

    @property
    def delta(self) -> float | None:
        if self.baseline is None or self.current is None:
            return None
        return round(self.current - self.baseline, 6)


@dataclass(frozen=True)
class Comparison:
    rows: list[Row]
    allow_missing: bool

    def with_status(self, *statuses: str) -> list[Row]:
        return [r for r in self.rows if r.status in statuses]

    @property
    def passed(self) -> bool:
        failing = ["regression"] if self.allow_missing else ["regression", "missing"]
        return not self.with_status(*failing)


def parse_metric_thresholds(items: list[str]) -> dict[str, float]:
    """Parse NAME=VALUE pairs, where NAME is `metric` or `task.metric`."""
    parsed: dict[str, float] = {}
    for item in items:
        name, sep, raw = item.partition("=")
        if not sep or not name:
            raise ResultsError(f"--metric-threshold expects NAME=VALUE, got {item!r}")
        try:
            value = float(raw)
        except ValueError as exc:
            raise ResultsError(f"--metric-threshold {item!r}: value is not a number") from exc
        if value < 0:
            raise ResultsError(f"--metric-threshold {item!r}: value must be >= 0")
        parsed[name] = value
    return parsed


def classify(
    baseline: float | None,
    current: float | None,
    threshold: float,
    lower_is_better: bool,
) -> str:
    if current is None:
        return "missing"
    if baseline is None:
        return "new"
    gain = baseline - current if lower_is_better else current - baseline
    if gain < -threshold - EPSILON:
        return "regression"
    if gain > EPSILON:
        return "improved"
    return "ok"


def compare(
    current: dict[str, Any],
    baseline: dict[str, Any],
    threshold: float = DEFAULT_THRESHOLD,
    overrides: dict[str, float] | None = None,
    allow_missing: bool = False,
) -> Comparison:
    """Diff every metric in the baseline and the current results."""
    overrides = overrides or {}
    lower = set(current.get("lower_is_better", [])) | set(baseline.get("lower_is_better", []))
    rows: list[Row] = []
    tasks = list(baseline["tasks"]) + [t for t in current["tasks"] if t not in baseline["tasks"]]
    for task in tasks:
        base_metrics = baseline["tasks"].get(task, {}).get("metrics", {})
        cur_metrics = current["tasks"].get(task, {}).get("metrics", {})
        metrics = list(base_metrics) + [m for m in cur_metrics if m not in base_metrics]
        for metric in metrics:
            limit = overrides.get(f"{task}.{metric}", overrides.get(metric, threshold))
            base_value = base_metrics.get(metric)
            cur_value = cur_metrics.get(metric)
            status = classify(base_value, cur_value, limit, metric in lower)
            rows.append(Row(task, metric, base_value, cur_value, limit, metric in lower, status))
    return Comparison(rows, allow_missing)


def _num(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def _delta(value: float | None) -> str:
    return "n/a" if value is None else f"{value:+.2f}"


def _table_row(row: Row) -> str:
    label = {
        "ok": "ok",
        "improved": "improved",
        "regression": "REGRESSION",
        "missing": "MISSING",
        "new": "new",
    }[row.status]
    metric = f"{row.metric} (lower is better)" if row.lower_is_better else row.metric
    cells = [metric, _num(row.baseline), _num(row.current), _delta(row.delta)]
    cells += [f"{row.threshold:g}", label]
    if row.status in ("regression", "missing"):
        cells = [f"**{c}**" for c in cells]
    return "| " + " | ".join(cells) + " |"


def render_report(
    comparison: Comparison,
    current: dict[str, Any],
    baseline: dict[str, Any],
    threshold: float,
) -> str:
    """Build the Markdown report. The last line is a CI-friendly verdict."""
    regressions = comparison.with_status("regression")
    missing = comparison.with_status("missing")
    improved = comparison.with_status("improved")
    verdict = "PASS" if comparison.passed else "FAIL"
    target = current.get("target", {})
    base_target = baseline.get("target", {})
    run = current.get("run", {})

    lines = [f"# BenchGate eval report: {current.get('suite', 'unknown suite')}", ""]
    if run.get("runner") == "mock":
        lines += ["> **Mock run.** These scores are fake and only test the pipeline.", ""]
    lines += [f"**Verdict: {verdict}**", "", "## Summary", "", "| | |", "|---|---|"]
    lines += [
        f"| Target | model `{target.get('model', '?')}`, prompt `{target.get('prompt', '?')}` |",
        f"| Baseline | model `{base_target.get('model', '?')}`, "
        f"prompt `{base_target.get('prompt', '?')}` |",
        f"| Default threshold | {threshold:g} points absolute |",
        f"| Metrics compared | {len(comparison.rows)} |",
        f"| Regressions | {f'**{len(regressions)}**' if regressions else '0'} |",
        f"| Missing metrics | {f'**{len(missing)}**' if missing else '0'} |",
        f"| Improvements | {len(improved)} |",
        "",
    ]
    if regressions or missing:
        lines += ["## Regressions", ""]
        for row in regressions:
            lines.append(
                f"- **{row.task} / {row.metric}**: {_num(row.baseline)} to {_num(row.current)} "
                f"({_delta(row.delta)}, limit {row.threshold:g})"
            )
        for row in missing:
            lines.append(f"- **{row.task} / {row.metric}**: in the baseline but not in this run")
        lines.append("")
    lines += ["## Metrics per task", ""]
    for task in dict.fromkeys(r.task for r in comparison.rows):
        lines += [
            f"### {task}",
            "",
            "| Metric | Baseline | Current | Delta | Limit | Status |",
            "|---|---:|---:|---:|---:|---|",
        ]
        lines += [_table_row(r) for r in comparison.rows if r.task == task]
        lines.append("")
    count = len(regressions) + (0 if comparison.allow_missing else len(missing))
    lines.append(f"RESULT: {verdict} ({count} failing metric{'s' if count != 1 else ''})")
    return "\n".join(lines) + "\n"


def update_baseline(current: dict[str, Any], baseline_path: Path) -> None:
    """Save the current results as the new baseline, with a note of when."""
    updated = dict(current)
    updated["baseline"] = {"updated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    save_json(baseline_path, updated)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compare BenchGate results to a baseline; exit 1 on regression.",
        epilog="Exit codes: 0 pass, 1 regression or missing metric, 2 bad input or usage.",
    )
    parser.add_argument("--results", required=True, type=Path, help="raw results JSON")
    parser.add_argument("--baseline", required=True, type=Path, help="baseline JSON")
    parser.add_argument(
        "--threshold",
        type=float,
        default=DEFAULT_THRESHOLD,
        help=f"max allowed drop in points (default {DEFAULT_THRESHOLD:g})",
    )
    parser.add_argument(
        "--metric-threshold",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="override for a metric or task.metric; repeatable",
    )
    parser.add_argument("--report", type=Path, help="write the Markdown report here")
    parser.add_argument(
        "--allow-missing",
        action="store_true",
        help="do not fail when a baseline metric is absent from the results",
    )
    parser.add_argument(
        "--update-baseline",
        action="store_true",
        help="save --results as the new baseline and exit (only after the user confirms)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.threshold < 0:
            raise ResultsError("--threshold must be >= 0")
        overrides = parse_metric_thresholds(args.metric_threshold)
        current = load_results(args.results, "results")
        if args.update_baseline:
            update_baseline(current, args.baseline)
            print(f"baseline updated: {args.baseline}")
            return 0
        baseline = load_results(args.baseline, "baseline")
    except ResultsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    comparison = compare(current, baseline, args.threshold, overrides, args.allow_missing)
    report = render_report(comparison, current, baseline, args.threshold)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(report, encoding="utf-8")
        print(f"wrote {args.report}")
        print(report.strip().splitlines()[-1])
    else:
        print(report, end="")
    return 0 if comparison.passed else 1


if __name__ == "__main__":
    sys.exit(main())
