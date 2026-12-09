# mad-skills

A collection of [Claude Agent Skills](https://code.claude.com/docs/en/skills) by
[madeleinekirk](https://github.com/madeleinekirk). Each skill is a folder under `skills/`
with a `SKILL.md`, optional scripts and references, and works as a Claude Code plugin.

| Skill | What it does |
|---|---|
| [`skill-check`](skills/skill-check/SKILL.md) | Lints every `skills/*/SKILL.md` against the Agent Skills rules and repo conventions, and tests whether sample prompts would trigger each skill. |

## Setup

The scripts need Python 3.11 or newer and PyYAML. If your default `python3` is older, or
PyYAML is not installed, create a virtual environment in the repo (`.venv/` is git-ignored):

```bash
python3 --version                                   # if older than 3.11, name a newer one below
python3.12 -m venv .venv                            # any Python 3.11+ (plain python3 if it is new enough)
.venv/bin/python -m pip install pyyaml pytest ruff  # Windows: .venv\Scripts\python
.venv/bin/python skills/skill-check/scripts/lint_skills.py
```

Use `.venv/bin/python` in place of `python3` for any command in this README. You do not need
to activate the environment. Claude does the same when the default `python3` is too old.

## Install

### As a Claude Code plugin

```text
/plugin marketplace add madeleinekirk/mad-skills
/plugin install skill-check@mad-skills
```

### Manually, as a personal skill

```bash
git clone https://github.com/madeleinekirk/mad-skills.git
mkdir -p ~/.claude/skills
ln -s "$PWD/mad-skills/skills/skill-check" ~/.claude/skills/skill-check
```

The skill's scripts need Python 3.11+ and PyYAML (`pip install pyyaml`).

## Skills

### skill-check

Ask Claude to "check my skills", "lint this skill", "validate SKILL.md" or "test skill
triggers", or run it before you commit changes under `skills/`. It checks frontmatter, the
description, body length, referenced files, a Gotchas section, scripts, and that each skill
is listed in `marketplace.json` and in the table above. Every check has an ID explained in
[`references/rules.md`](skills/skill-check/references/rules.md).

```bash
python3 skills/skill-check/scripts/lint_skills.py                  # all skills, exit 1 on any error
python3 skills/skill-check/scripts/lint_skills.py --skill skill-check --max-lines 300 --json
python3 skills/skill-check/scripts/check_triggers.py --mode judge  # or leave --mode auto
```

CI runs the lint, so a broken skill fails the build. More in
[`skills/skill-check/README.md`](skills/skill-check/README.md).

## Development

```bash
pip install pyyaml pytest ruff
ruff check . && ruff format --check .
pytest
python skills/skill-check/scripts/lint_skills.py
claude plugin validate .
```
