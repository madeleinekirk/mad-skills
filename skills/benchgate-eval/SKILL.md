---
name: benchgate-eval
description: Run a BenchGate eval suite against a model or prompt config, compare the scores to a saved baseline, flag regressions past a threshold, and write a Markdown pass/fail report for CI. Use when the user asks to "run evals", "benchmark this model" or "benchmark this prompt", "check for regressions", or compare two model or prompt versions, or asks whether a prompt or model change is safe to ship. Also use when they want to update or accept a new eval baseline. Not for writing new eval cases or analyzing individual failing cases.
---

# BenchGate eval runner

Runs a BenchGate suite, diffs it against a baseline JSON kept in the repo, and writes a
Markdown report with a CI-ready verdict. Two scripts do the work; you orchestrate them and
report the outcome. Both need Python 3.11+ (`run_eval.py` also needs PyYAML) and both
support `--help`.

## Rules

- Never edit golden datasets (`evals/**/golden*.jsonl`), rubrics, or thresholds in
  `*.benchgate.yaml` to make a run pass. If a threshold or label looks wrong, say why and
  let the user decide. Fix regressions by changing the prompt, context or code.
- Never update the baseline unless the user has said yes in this conversation, after seeing
  the report. A request to "run evals" is not consent to change the baseline.
- Full-suite or frontier-judge runs cost money. Ask before running one. Prefer the smoke
  suite unless the user asks for the full one.
- Never present `--mock` output as a real eval. Mock scores are fake and only test the
  pipeline. The report says so at the top.
- This repo's scripts only read BenchGate output. Do not modify BenchGate itself.

## Workflow

1. **Collect inputs.** You need: the suite file, the target model, the target prompt, and
   the baseline file. Infer what you can from the repo and the request (look for
   `evals/*.benchgate.yaml` and a `*baseline*.json` near it). Ask only for what is missing.
   For "compare two versions", run the workflow once per version against the same baseline
   (or use the first version's results as the baseline for the second), and say which.
2. **Check the BenchGate command.** `run_eval.py` calls BenchGate through a command template
   from `--cmd` or `$BENCHGATE_CMD`. If neither is set, look in the repo for how BenchGate is
   invoked (Makefile `evals` target, README) and ask the user to confirm the template. If
   BenchGate is not implemented yet, stop and say so. Do not fall back to `--mock` silently.
3. **Run the suite.**
   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/run_eval.py" \
     --suite evals/incident.benchgate.yaml --model <model> --prompt <prompt> \
     --out .benchgate/reports/<suite>-<timestamp>.json
   ```
   Exit 2 means bad input or configuration; exit 3 means the BenchGate command failed. Show
   the error and fix the cause. Do not retry blindly, since runs can cost money.
4. **Compare to the baseline.**
   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/compare_baseline.py" \
     --results .benchgate/reports/<suite>-<timestamp>.json \
     --baseline <baseline.json> --report .benchgate/reports/<suite>-<timestamp>.md
   ```
   Default threshold is 2 points absolute on any metric. Use `--threshold N` or repeatable
   `--metric-threshold metric=N` (or `task.metric=N`) only when the user asks for a
   different limit. Exit 0 = PASS, exit 1 = FAIL (regression or missing metric), exit 2 =
   bad input.
5. **Report.** Read the Markdown report and tell the user: the verdict, the regressions
   (task, metric, baseline to current, delta), notable improvements, and the path of the
   report. If it failed, name the likely cause only if the evidence supports it, and offer
   to dig into the failing cases. Keep it short and put numbers first.
6. **Baseline update (only on request).** If the verdict is PASS and the user wants the new
   scores to become the baseline, or they accept a FAIL on purpose, ask once: "Replace
   `<baseline path>` with this run?" Only after a clear yes, run:
   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/compare_baseline.py" \
     --results <results.json> --baseline <baseline.json> --update-baseline
   ```
   Then show `git diff --stat` for the baseline file. Do not commit unless asked.

## Using this in CI

`compare_baseline.py` exits 1 on regression, so a CI step can run it directly after the
eval step and fail the job. Post the Markdown report as a job summary or PR comment.

## When to read the reference

Read [references/metrics.md](references/metrics.md) when the user asks what a metric means,
how thresholds, direction or missing metrics are handled, or what the results JSON must
look like (for example to wire up the BenchGate command). It also holds the exit-code table.

## Examples

`examples/sample_suite.yaml` and `examples/baseline.json` show the suite and baseline
shapes. To test the plumbing without BenchGate:

```bash
python3 "${CLAUDE_SKILL_DIR}/scripts/run_eval.py" --suite "${CLAUDE_SKILL_DIR}/examples/sample_suite.yaml" \
  --model example-model --prompt incident@1.0.0 --out /tmp/run.json --mock --mock-drift -3
```
