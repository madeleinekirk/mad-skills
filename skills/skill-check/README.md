# skill-check

Checks the other skills in this repo: static lint of every `skills/*/SKILL.md`, plus
trigger tests that ask whether a prompt would make Claude load the skill.

## Install

As a Claude Code plugin from this repo's marketplace:

```text
/plugin marketplace add madeleinekirk/mad-skills
/plugin install skill-check@mad-skills
```

Or as a personal skill (symlinked, so edits in the repo take effect immediately):

```bash
mkdir -p ~/.claude/skills
ln -s "$PWD/skills/skill-check" ~/.claude/skills/skill-check
```

## Use it

Say any of these in a repo that has a `skills/` folder:

- "check my skills"
- "lint this skill" / "lint skills/foo"
- "validate SKILL.md"
- "test skill triggers for foo"
- "I changed a skill, check it before I push"

Claude runs the scripts, shows the report and offers fixes. It never edits a skill's
description without asking.

## Use it without Claude

```bash
python3 skills/skill-check/scripts/lint_skills.py                    # every skill
python3 skills/skill-check/scripts/lint_skills.py --skill my-skill   # one skill
python3 skills/skill-check/scripts/lint_skills.py --max-lines 300    # stricter body limit
python3 skills/skill-check/scripts/lint_skills.py --json             # machine-readable
python3 skills/skill-check/scripts/lint_skills.py --no-exec          # never run scripts

python3 skills/skill-check/scripts/check_triggers.py                 # tested if claude works
python3 skills/skill-check/scripts/check_triggers.py --mode judge    # never calls claude
python3 skills/skill-check/scripts/check_triggers.py --skill foo --runs 3 --max-budget-usd 0.25
# --runs N repeats every prompt; without it, prompts run once and `flaky: true` prompts 3 times
```

`lint_skills.py` exits 1 if any check is an error (warnings and info do not fail), so it
works as a CI step. `check_triggers.py` exits 1 on a miss and 2 if headless runs fail.
Each lint run appends a line to `runs.log` in this folder (git-ignored):

```text
2026-12-09T14:02:11Z skills=skill-check errors=0 warnings=0 result=PASS
```

## Trigger tests

Put `tests/triggers.yaml` in a skill folder:

```yaml
should_trigger:
  - "check my skills"
should_not_trigger:
  - "write a Python function that parses YAML"
```

A prompt that triggers only some of the time can be marked flaky. It then runs 3 times by
default and counts as a trigger if more than half of the runs invoke the skill (majority
vote). Other prompts run once. An explicit `--runs N` applies to every prompt.

```yaml
should_trigger:
  - prompt: "I'm about to commit, make sure no API keys are left in"
    flaky: true
```

With `claude` installed and logged in, each prompt is run headless and labelled **tested**.
The skill is added through a temporary plugin, so the other skills in this repo are not
loaded, but skills you already have installed still are and can compete for the prompt.
Otherwise the script prints the prompts and the description
for Claude to judge and the results are labelled **judged**. Headless runs cost API money
(default cap $0.50 per run) and are not deterministic.

## Requirements

- Python 3.11 or newer and PyYAML (`pip install pyyaml`)
- For tested trigger results: the `claude` CLI, logged in
- `lint_skills.py` executes each skill's scripts with `--help`; use `--no-exec` for code
  you do not trust

Details on every check, why it exists and how to fix it: [references/rules.md](references/rules.md).
