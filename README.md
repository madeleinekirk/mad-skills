# mad-skills

A collection of [Claude Agent Skills](https://code.claude.com/docs/en/skills) by
[madeleinekirk](https://github.com/madeleinekirk). Each skill is a folder under `skills/`
with a `SKILL.md`, optional scripts and references, and works as a Claude Code plugin.

| Skill | What it does |
|---|---|
| [`benchgate-eval`](skills/benchgate-eval/SKILL.md) | Runs a BenchGate eval suite, compares it to a saved baseline, flags regressions past a threshold, and writes a CI-ready Markdown report. |

<!-- TODO: replace with a real recording of benchgate-eval in action -->
![Demo GIF placeholder](docs/demo.gif)

## Install

### As a Claude Code plugin

```text
/plugin marketplace add madeleinekirk/mad-skills
/plugin install benchgate-eval@mad-skills
```

On Claude Code 2.1.275 or later you can do it in one step:

```text
/plugin install benchgate-eval --marketplace madeleinekirk/mad-skills
```

### Manually, as a personal skill

```bash
git clone https://github.com/madeleinekirk/mad-skills.git
mkdir -p ~/.claude/skills
ln -s "$PWD/mad-skills/skills/benchgate-eval" ~/.claude/skills/benchgate-eval
```

The skill's scripts need Python 3.11+ and PyYAML (`pip install pyyaml`).

## Skills

### benchgate-eval

Ask Claude things like "run evals on the new incident prompt", "check for regressions
against the baseline" or "benchmark model A vs model B". Claude runs the suite, compares it
with the baseline, and reports a PASS or FAIL. It only updates the baseline when you
confirm.

The scripts also work without Claude, for example in CI:

```bash
export BENCHGATE_CMD='uv run benchgate run --suite {suite} --model {model} --prompt {prompt} --out {out}'

python3 skills/benchgate-eval/scripts/run_eval.py \
  --suite evals/incident.benchgate.yaml --model my-model --prompt incident@1.1.0 \
  --out .benchgate/reports/run.json

python3 skills/benchgate-eval/scripts/compare_baseline.py \
  --results .benchgate/reports/run.json --baseline evals/baselines/incident.json \
  --report .benchgate/reports/run.md   # exit code 1 on regression
```

The default regression limit is 2 points absolute on any metric; change it with
`--threshold` or `--metric-threshold`. Details, the results JSON format and how to wire up
BenchGate are in [`references/metrics.md`](skills/benchgate-eval/references/metrics.md).

Without BenchGate you can still try the pipeline with `--mock`, which produces fake,
clearly labelled scores:

```bash
python3 skills/benchgate-eval/scripts/run_eval.py \
  --suite skills/benchgate-eval/examples/sample_suite.yaml \
  --model example-model --prompt incident@1.0.0 --out /tmp/run.json --mock --mock-drift -3
python3 skills/benchgate-eval/scripts/compare_baseline.py \
  --results /tmp/run.json --baseline skills/benchgate-eval/examples/baseline.json
```

## Development

```bash
pip install pyyaml pytest ruff
ruff check . && ruff format --check .
pytest
claude plugin validate .
```
