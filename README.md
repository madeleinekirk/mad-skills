# mad-skills

A collection of [Claude Agent Skills](https://code.claude.com/docs/en/skills) by
[madeleinekirk](https://github.com/madeleinekirk). Each skill is a folder under `skills/`
with a `SKILL.md`, optional scripts and references, and works as a Claude Code plugin.

| Skill | What it does |
|---|---|
| [`skill-check`](skills/skill-check/SKILL.md) | Lints every `skills/*/SKILL.md` against the Agent Skills rules and repo conventions, and tests whether sample prompts would trigger each skill. |
| [`repo-preflight`](skills/repo-preflight/SKILL.md) | Pre-commit and pre-push checks for a Python repo: ruff, type checking, pytest, secrets scan, repo hygiene and README freshness. Reports PASS or FAIL, never fixes or pushes. |
| [`job-tailor`](skills/job-tailor/SKILL.md) | Tailors a job application to one posting from your own profile: fit analysis, resume bullets, cover letter and keyword coverage, with a check that nothing is invented. Profile and outputs stay outside the repo. |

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
/plugin install repo-preflight@mad-skills
/plugin install job-tailor@mad-skills
```

### Manually, as a personal skill

```bash
git clone https://github.com/madeleinekirk/mad-skills.git
mkdir -p ~/.claude/skills
ln -s "$PWD/mad-skills/skills/skill-check" ~/.claude/skills/skill-check
ln -s "$PWD/mad-skills/skills/repo-preflight" ~/.claude/skills/repo-preflight
ln -s "$PWD/mad-skills/skills/job-tailor" ~/.claude/skills/job-tailor
```

skill-check's scripts need Python 3.11+ and PyYAML (`pip install pyyaml`). repo-preflight
needs Python 3.11+ only, and so does job-tailor.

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

### repo-preflight

Ask Claude to "preflight this repo", "check this repo before I commit" or "is this ready to
push?", or run it yourself in any Python repo. It runs ruff, a type checker (only if
configured), pytest, a secrets scan, repo hygiene checks and README freshness, skips with a
stated reason whatever is not configured, and prints an overall PASS or FAIL. It never fixes,
commits or pushes. Every check has an ID explained in
[`references/checks.md`](skills/repo-preflight/references/checks.md).

```bash
python3 skills/repo-preflight/scripts/preflight.py                  # exit 1 on any error
python3 skills/repo-preflight/scripts/preflight.py --only RP005 --json
python3 skills/repo-preflight/scripts/scan_secrets.py --staged      # secrets only
```

CI runs it on this repo too. More in
[`skills/repo-preflight/README.md`](skills/repo-preflight/README.md).

### job-tailor

Paste or link a job posting and ask Claude to "tailor my resume", "write a cover letter",
"check if I'm a fit" or "prep my application". It reads your profile from outside the repo
(`~/.config/job-tailor/profile.md`, or the path in `JOB_TAILOR_PROFILE`, created with you on
first use from [`profile-template.md`](skills/job-tailor/references/profile-template.md)),
writes a fit analysis, resume bullets, a cover letter and a keyword report to
`~/Documents/job-applications/<company>-<role>/` (or under `JOB_TAILOR_OUT`), and appends a row
to the tracker there. It never invents experience: the provenance check fails if a number,
date, employer or school is not in your profile.

```bash
python3 skills/job-tailor/scripts/check_provenance.py \
  --profile skills/job-tailor/references/profile-template.md \
  --posting tests/fixtures/job_tailor/posting.md --dir tests/fixtures/job_tailor/good
python3 skills/job-tailor/scripts/keyword_coverage.py --help
```

More in [`skills/job-tailor/README.md`](skills/job-tailor/README.md).

## Development

```bash
pip install pyyaml pytest ruff
ruff check . && ruff format --check .
pytest
python skills/skill-check/scripts/lint_skills.py
python skills/repo-preflight/scripts/preflight.py
claude plugin validate .
```
