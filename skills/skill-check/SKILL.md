---
name: skill-check
description: Checks the skills in this repo for spec compliance and reliable triggering. Lints every skills/*/SKILL.md (frontmatter, description, body length, referenced files, Gotchas section, scripts, marketplace.json and README listing) and tests whether sample prompts would invoke each skill. Use when the user asks to "check my skills", "lint this skill", "validate SKILL.md" or "test skill triggers", and before they commit or push changes under skills/.
---

# skill-check

Two scripts do the work; you run them, show the Markdown report, and help fix what they
find. Both need Python 3.11+ and PyYAML, and both support `--help`.

## Workflow

1. **Lint (always).** Run from the repo root, add `--skill <name>` if the user named one:
   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/lint_skills.py" [--skill <name>] [--max-lines N]
   ```
   Show the report as is. Exit 0 = PASS, exit 1 = at least one error. Each finding has an
   ID such as `SC004`; [references/rules.md](references/rules.md) says why it exists and
   how to fix it. Offer fixes for errors. Do not apply a fix to a skill's description
   without asking first.
2. **Trigger check (when asked, or when a description changed).**
   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/check_triggers.py" [--skill <name>]
   ```
   It reads `tests/triggers.yaml` in each skill folder. Prompts run through `claude -p`
   are labelled **tested**. If `claude` is missing or errors, the script prints a judging
   packet instead: judge each prompt against the description yourself, label the results
   **judged**, and never call them tested.
3. **Misses.** For each prompt that did not behave as expected, say so and propose a
   better description as a diff. Wait for a yes before editing anything.
4. **Report.** Give the overall PASS or FAIL, then errors, warnings and misses, numbers
   first. Every lint run appends a line to `runs.log` next to this file (git-ignored).

Test files for each skill live in `tests/triggers.yaml` (keys `should_trigger` and
`should_not_trigger`). See the example in `tests/triggers.yaml` of this skill. An entry can
be a string, or `{prompt: "...", flaky: true}` for a prompt that triggers only some of the
time: it runs 3 times and is judged by majority vote, while other prompts run once.

## Gotchas

- The scripts need Python 3.11+ and PyYAML. If `python3 --version` is older, or a script
  fails with `ImportError: cannot import name 'UTC'` or `No module named 'yaml'`, run it
  with the repo's virtual environment instead: `.venv/bin/python <script>`. The setup
  steps are in the repo README under "Setup".
- macOS (APFS) and Windows are case-insensitive by default, so `skill.md` and `SKILL.md`
  look like the same file to `exists()` or `is_file()`. SC001 therefore lists the directory
  and compares the exact name, so a wrongly cased file fails the same way on every OS. Do
  the same in any new check that depends on a filename's case, and do not trust a green
  local run for that kind of check until CI (Linux) agrees.
- Run from the repo root. The scripts look for `skills/` upward from the current directory
  and fall back to the repo this skill lives in. The report header names the root used.
- The lint executes each script with `--help` (10-second timeout). Pass `--no-exec` when
  checking a skill you do not trust.
- A description "when" check is a heuristic, so it only warns. Do not "fix" a description
  just to satisfy the cue words if it already says when to use the skill.
- Headless trigger tests cost API money and are not deterministic. Mark a known-wobbly
  prompt `flaky: true` (3 runs by default), or use `--runs N` to repeat every prompt, and
  `--max-budget-usd` to cap each call. A single miss is weak evidence.
- Never edit a skill's `description` to fix a trigger miss without the user's go-ahead.
- A project's CLAUDE.md that names the lint command can make Claude run the script directly
  instead of loading this skill. Trigger tests run from an empty directory for this reason:
  inside a repo with such instructions the lint still runs, but the skill may not load.
