# mad-skills

**Tested Claude Agent Skills: a skill linter, a pre-commit preflight, and an honest job-application tailor.**

[![ci](https://github.com/madeleinekirk/mad-skills/actions/workflows/ci.yml/badge.svg)](https://github.com/madeleinekirk/mad-skills/actions/workflows/ci.yml)
[![license](https://img.shields.io/github/license/madeleinekirk/mad-skills)](https://github.com/madeleinekirk/mad-skills)

A collection of [Claude Agent Skills](https://code.claude.com/docs/en/skills) by
[madeleinekirk](https://github.com/madeleinekirk). Each skill is a folder under `skills/`
with a `SKILL.md`, scripts and references, and installs as a Claude Code plugin.

<!--
Demo GIF placeholder. To add one, record it and save it as docs/demo.gif, then replace the
"Demo coming soon" line below with:  ![demo](docs/demo.gif)

With vhs (https://github.com/charmbracelet/vhs): write docs/demo.tape, for example
    Output docs/demo.gif
    Set Width 1200
    Set Height 600
    Type ".venv/bin/python skills/skill-check/scripts/lint_skills.py"
    Enter
    Sleep 5s
and run `vhs docs/demo.tape`.

With asciinema: `asciinema rec demo.cast`, run the command, exit, then convert the cast to a GIF
with agg (`agg demo.cast docs/demo.gif`).
Keep it short (under 15 seconds) and never record a real profile or a real job posting.
-->
*Demo coming soon.*

## Skills

| Skill | What it does | Type | Example prompt |
|---|---|---|---|
| [`skill-check`](skills/skill-check/SKILL.md) | Lints every `skills/*/SKILL.md` against the Agent Skills rules and repo conventions, and tests whether sample prompts would trigger each skill. | verification | "check my skills" |
| [`repo-preflight`](skills/repo-preflight/SKILL.md) | Pre-commit and pre-push checks for a Python repo: ruff, type checking (if configured), pytest, secrets scan, repo hygiene and README freshness. Reports PASS or FAIL, never fixes or pushes. | verification | "is this ready to push?" |
| [`job-tailor`](skills/job-tailor/SKILL.md) | Tailors a job application to one posting from your own profile: fit analysis, resume bullets, cover letter and keyword coverage, with a check that nothing is invented. Profile and outputs stay outside the repo. | workflow | "Tailor my resume bullets to this posting: ..." |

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

> **Run each `ln -s` only once.** If the link already exists, a second `ln -s` follows it and
> creates a new link *inside* the skill folder in your clone, so the skill ends up containing
> a link to itself. To re-link safely use `ln -sfn` (same arguments), which replaces the
> existing link.

The scripts need Python 3.11+. skill-check also needs PyYAML (`pip install pyyaml`).

## What each skill does

- **skill-check:** checks frontmatter, the description, body length, referenced files, a
  Gotchas section, scripts, and that each skill is in `marketplace.json` and the table above.
  Every check has an ID explained in [`rules.md`](skills/skill-check/references/rules.md).
  More in [`skills/skill-check/README.md`](skills/skill-check/README.md).
- **repo-preflight:** runs the checks configured in the repo, says which it skipped and why,
  and prints an overall PASS or FAIL. Check IDs are in
  [`checks.md`](skills/repo-preflight/references/checks.md). More in
  [`skills/repo-preflight/README.md`](skills/repo-preflight/README.md).
- **job-tailor:** reads your profile from outside the repo (`~/.config/job-tailor/profile.md`,
  or the path in `JOB_TAILOR_PROFILE`), writes a fit analysis, resume bullets, a cover letter
  and a keyword report to `~/Documents/job-applications/<company>-<role>/` (or under
  `JOB_TAILOR_OUT`), and appends a row to the tracker there. First use walks you through
  creating the profile from [`profile-template.md`](skills/job-tailor/references/profile-template.md),
  a fictional example. More in [`skills/job-tailor/README.md`](skills/job-tailor/README.md).

```bash
python3 skills/skill-check/scripts/lint_skills.py                   # all skills, exit 1 on any error
python3 skills/repo-preflight/scripts/preflight.py --only RP005     # secrets scan only
python3 skills/job-tailor/scripts/check_provenance.py \
  --profile skills/job-tailor/references/profile-template.md \
  --posting tests/fixtures/job_tailor/posting.md --dir tests/fixtures/job_tailor/good
```

## How these skills are tested

- **CI** runs on every push and pull request, on Python 3.11 and 3.12: ruff check and format,
  pytest, the skill-check lint of every skill, and repo-preflight on this repo.
- **skill-check lints every skill** in `skills/` and fails the build on any error, including a
  skill missing from `marketplace.json` or from the table above.
- **Headless trigger tests.** Each skill has a triggers file in its own tests folder: prompts that should and
  should not load it. skill-check runs them through `claude -p`; a prompt marked `flaky` runs 3
  times and is judged by majority vote (`--runs N` applies that to every prompt). They cost API
  money and are not deterministic, so they run locally, not in CI.
- **Provenance checks in job-tailor.** `check_provenance.py` fails if a number, date, employer
  or school in the resume bullets or cover letter is not in your profile, and reports names
  that come only from the posting. It is a token check: it cannot verify claims written in
  words, so you still read the bullets.
- **Tests that found a real bug.** skill-check's own test suite failed on macOS because its
  SKILL.md-exists check ignored letter case on case-insensitive filesystems; it now compares
  the exact filename on every OS.

## Development

Create a virtual environment in the repo (`.venv/` is git-ignored) and use it for every command:

```bash
python3.12 -m venv .venv                            # any Python 3.11+
.venv/bin/python -m pip install pyyaml pytest ruff  # Windows: .venv\Scripts\python
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/python -m pytest
.venv/bin/python skills/skill-check/scripts/lint_skills.py
.venv/bin/python skills/repo-preflight/scripts/preflight.py
```

Contributor rules are in [`CLAUDE.md`](CLAUDE.md).
