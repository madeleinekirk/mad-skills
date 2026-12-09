# Metrics, thresholds and the results format

## Scale

Every metric is a score from 0 to 100. If BenchGate reports 0-1 values, multiply by 100 in
the BenchGate command or in a wrapper before writing the results file. "2 points" always
means 2 on the 0-100 scale, so 0.02 on a 0-1 scale.

## Regression rule

For each metric in the baseline, compare the new score to the baseline score.

- Higher-is-better metrics regress when `baseline - current > threshold`.
- Lower-is-better metrics (listed in `lower_is_better`) regress when
  `current - baseline > threshold`.
- The comparison is strict. A drop of exactly the threshold passes. Float noise below
  `0.000001` is ignored.
- The default threshold is 2.0 points, absolute (not relative). A fall from 90 to 88.01 is
  a regression; 90 to 88.00 is not.
- Override per run with `--threshold N`, and per metric with `--metric-threshold NAME=N`.
  `NAME` is either `metric` (all tasks) or `task.metric` (one task, which wins).

Thresholds here are regression limits against a baseline. They are separate from the
absolute gates in `*.benchgate.yaml` (such as `min` or `max_cost_usd`), which this skill
never edits.

## Row status

| Status | Meaning | Fails the run? |
|---|---|---|
| `ok` | Within the threshold, or unchanged | No |
| `improved` | Better than the baseline | No |
| `regression` | Worse than the baseline by more than the threshold | Yes |
| `missing` | In the baseline, absent from the new results | Yes, unless `--allow-missing` |
| `new` | In the new results, absent from the baseline | No |

A missing metric fails by default because a dropped metric or task would otherwise hide a
regression. Use `--allow-missing` only when a metric was removed on purpose, and then
update the baseline.

## Metric meanings (typical)

These are the common definitions; your BenchGate suite decides the real ones.

| Metric | Meaning | Direction |
|---|---|---|
| `accuracy` | Share of cases whose output matches the expected answer or schema | Higher |
| `macro_f1` | F1 averaged over classes, so rare classes count equally | Higher |
| `faithfulness` | Share of claims supported by the provided context (often judge-scored) | Higher |
| `citation_f1` | F1 of cited ids against the gold citations | Higher |
| `hallucination_rate` | Share of outputs with unsupported claims | Lower |

Judge-scored metrics are noisier than exact-match ones. If a metric moves by about the
threshold between two runs of the same config, raise its threshold with
`--metric-threshold` rather than lowering the bar everywhere.

## Results file (schema_version 1)

Both the raw results and the baseline use the same shape:

```json
{
  "schema_version": 1,
  "suite": "sample_suite",
  "target": {"model": "example-model", "prompt": "incident@1.0.0"},
  "run": {"runner": "cmd", "started_at": "2026-01-01T00:00:00+00:00", "duration_s": 12.3},
  "lower_is_better": ["hallucination_rate"],
  "tasks": {
    "incident_summary": {"n_cases": 40, "metrics": {"accuracy": 91.2}}
  }
}
```

`schema_version`, `tasks`, and each task's non-empty `metrics` are required. Everything else
is optional. `run_eval.py` fills in `schema_version`, `suite`, `target` and `run` itself.

### Wiring up BenchGate

`run_eval.py` runs the command template from `--cmd` or `$BENCHGATE_CMD` with these
placeholders: `{suite}`, `{model}`, `{prompt}`, `{out}`. The command must write a JSON
object to `{out}` with at least a `tasks` key shaped as above (it may also set
`lower_is_better` and `run`). Example:

```bash
export BENCHGATE_CMD='uv run benchgate run --suite {suite} --model {model} --prompt {prompt} --out {out}'
```

The command is split with shell-style quoting and run without a shell, so pipes and
redirects do not work. Put them in a wrapper script and call that.

## Exit codes

| Script | 0 | 1 | 2 | 3 |
|---|---|---|---|---|
| `run_eval.py` | results saved | not used | bad input or config | BenchGate command failed |
| `compare_baseline.py` | PASS (or baseline updated) | FAIL: regression or missing metric | bad input or usage | not used |
