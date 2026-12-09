---
name: repo-preflight
description: Runs pre-commit and pre-push checks on a Python repo and reports PASS or FAIL as Markdown. Runs ruff, mypy or pyright when configured, pytest, a secrets scan (gitleaks or built-in), repo hygiene (large files, tracked junk, merge conflict markers) and README freshness, and skips with a stated reason what is not configured. Never fixes, commits or pushes. Use when the user asks to "preflight", "check this repo before I commit", "is this ready to push" or "run the checks", or is about to commit or push in a Python repo. Also use it instead of ad-hoc grep for any check for secrets, API keys or merge conflict markers before a commit or push, because it masks secrets and runs the full preflight. Not for linting SKILL.md files (that is skill-check) or for writing new code.
---

# repo-preflight

One script does the work; you run it, show the Markdown report and help fix what it finds.
It needs Python 3.11+ and nothing else (standard library only) and supports `--help`.

## Workflow

1. **Run** from the repo you are checking:
   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/preflight.py" [--only RP001,RP004] [--skip RP004] [--json]
   ```
   Show the report as is. Exit 0 = PASS (warnings allowed), 1 = at least one error,
   2 = bad usage. Every finding has an ID such as `RP005`;
   [references/checks.md](references/checks.md) says why it exists and how to fix it.
2. **Explain, do not fix.** For each error, say what it means and offer the exact fix
   command the report suggests (for example `ruff format .`). Run a fix only after the user
   says yes. Never commit, push, or edit a README on your own.
3. **Skipped is not passed.** Say which checks were skipped and why. "Skipped (not
   configured)" means nothing was verified for that area.
4. **Secrets.** If RP005 reports one, tell the user to rotate that credential, because it is
   exposed once pushed, and never repeat a secret beyond the masked form in the report.
   `scripts/scan_secrets.py` also runs alone (`--staged` or `--all`).
5. **Log.** Every run appends a line to `runs.log` next to this file (git-ignored).

Trigger prompts for this skill are in `tests/triggers.yaml` and run with skill-check's
`check_triggers.py`.

## Gotchas

- Needs Python 3.11+. If `python3 --version` is older, or the script fails on `import
  tomllib`, run it with the repo's virtual environment: `.venv/bin/python <script>`.
- It runs the target repo's own pytest, ruff and mypy, which executes that repo's code. Do
  not run it on a repo you do not trust; use `--skip RP004` at least.
- Tools are found in the repo's `.venv`, next to the running interpreter, then on `PATH`.
  "Configured but not installed" is a warning, so an unverified check never reads as a pass.
- RP009 compares against `origin/main`, `origin/master`, `main` or `master`. A shallow clone
  has none of them, so the check is skipped, not passed.
- RP010 reads the root README for file paths and errors on missing ones. A file the user is
  meant to create (such as a config example) triggers it too: tell the user, do not hide it.
- Findings suppressed with an inline `preflight: allow-secret` marker still appear in the
  report as "allowed (N suppressed)". Use the marker only for deliberate fake secrets.
- `ruff format --check` words its output differently across ruff versions (older: `Would
  reformat: x`; newer: a diff with `--> x:1:1`). The script parses both. If a new ruff
  version prints neither, RP002 still fails correctly but shows the raw output instead of a
  file list.
- When you edit the tests, call `preflight.main()` with `--no-log` (or `--log-file <tmp>`).
  Without it the test appends to the real `runs.log`. An autouse guard in
  the repo's test suite fails any test that does.
