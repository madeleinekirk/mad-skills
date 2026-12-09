# Working rules for this repo

These apply to every change here, by hand or by Claude.

- **Use `.venv/bin/python`**, not `python3`. The repo needs Python 3.11+ and the system
  `python3` may be older. Setup is in the README under "Setup". Run tools the same way:
  `.venv/bin/ruff`, `.venv/bin/python -m pytest`.
- **Piping hides failures.** `cmd | tail` returns the exit code of `tail`, not `cmd`. When you
  pipe or filter lint or test output, run `set -o pipefail` first, or write the output to a
  file and check the exit code of the command itself (`echo $?`). Never chain `&&` after a
  pipe you have not checked.
- **Never push before all three pass**, each checked by exit code:
  1. `.venv/bin/ruff check .` and `.venv/bin/ruff format --check .`
  2. `.venv/bin/python -m pytest`
  3. Run the skill-check skill on all skills and confirm it reports PASS

  CI runs the same checks (plus repo-preflight), and a red push stays in the PR history.
- **Paths in a skill's SKILL.md must be inside that skill's folder** (SC010 resolves them
  there). This includes the Gotchas section. Do not name `tests/...` at the repo root or
  another skill's files; describe them in words instead.
- **Tests must not touch real run logs.** Call `main()` with `--no-log` or a temporary
  `--log-file`, never the default `runs.log`.
- **Do not edit a skill's `description` to fix a trigger miss** without the owner's OK.
  Propose the diff first. Do not merge pull requests.
