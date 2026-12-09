# repo-preflight

Answers "is this ready to commit and push?" for a Python repo. It detects what the repo uses,
runs only what is configured or installed, and prints a Markdown report with an overall PASS
or FAIL. It never fixes, commits or pushes; it only suggests the exact fix command.

## Install

As a Claude Code plugin from this repo's marketplace:

```text
/plugin marketplace add madeleinekirk/mad-skills
/plugin install repo-preflight@mad-skills
```

Or as a personal skill (symlinked, so edits in the repo take effect immediately):

```bash
mkdir -p ~/.claude/skills
ln -s "$PWD/skills/repo-preflight" ~/.claude/skills/repo-preflight
```

## Use it

Say any of these in a Python repo:

- "preflight this repo"
- "check this repo before I commit"
- "is this ready to push?"
- "run the checks"

## Use it without Claude

```bash
python3 skills/repo-preflight/scripts/preflight.py                    # all checks, exit 1 on error
python3 skills/repo-preflight/scripts/preflight.py --root ../other    # another repo
python3 skills/repo-preflight/scripts/preflight.py --only RP005,RP008 # just some checks
python3 skills/repo-preflight/scripts/preflight.py --skip RP004 --json
python3 skills/repo-preflight/scripts/preflight.py --no-log           # do not write runs.log

python3 skills/repo-preflight/scripts/scan_secrets.py --staged        # secrets only, staged
python3 skills/repo-preflight/scripts/scan_secrets.py --all           # secrets only, tracked
```

| ID | Check | Severity |
|---|---|---|
| RP001 | `ruff check` | error |
| RP002 | `ruff format --check` | error |
| RP003 | mypy / pyright, only if configured | error |
| RP004 | pytest, if tests exist | error |
| RP005 | secrets in staged and tracked files | error |
| RP006 | files over 5 MB | warning |
| RP007 | tracked files `.gitignore` should cover | warning |
| RP008 | merge conflict markers | error |
| RP009 | code changed, README did not | warning |
| RP010 | README references missing files | error |

A check that does not apply is shown as `skipped (not configured)`, never dropped. Each run
appends a line to `runs.log` in this folder (git-ignored):

```text
2026-12-09T14:02:11Z root=my-repo errors=0 warnings=1 skipped=1 ran=RP001,RP002,RP004 result=PASS
```

## Secrets

Uses gitleaks if installed, otherwise a built-in regex scanner. A secret is never printed in
full: all but the last 4 characters are masked. A line with the comment
`preflight: allow-secret` is suppressed but still listed as "allowed (N suppressed)".

## Requirements

Python 3.11 or newer; standard library only. Optional: ruff, mypy or pyright, pytest and
gitleaks, which are used when found (in the repo's `.venv`, next to the running Python, or on
`PATH`). It runs the target repo's own tests, so do not point it at code you do not trust.

Details on every check and how to fix it: [references/checks.md](references/checks.md).
