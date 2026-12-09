# skill-check rules

Every finding printed by `scripts/lint_skills.py` has an ID. This file says what each check
looks at, why it exists and how to fix a failure.

## Contents

- [Severity](#severity)
- [Where the rules come from](#where-the-rules-come-from)
- [Per-skill checks SC001 to SC018](#per-skill-checks)
- [Repository checks SC100 and SC101](#repository-checks)
- [Trigger checks](#trigger-checks)
- [Run log](#run-log)

## Severity

| Level | Meaning | Effect on exit code |
|---|---|---|
| error | Breaks the spec, the install or a repo convention | exit 1 |
| warning | Probably a mistake or a missed best practice | none |
| info | Worth knowing, nothing to fix | none |

## Where the rules come from

- **Anthropic skill best practices** (platform.claude.com, "Skill authoring best
  practices"): name at most 64 characters of lowercase letters, digits and hyphens, no
  reserved words `anthropic` or `claude`, no XML tags; description non-empty, at most 1,024
  characters, no XML tags, third person, says what the skill does and when to use it; body
  under 500 lines; references one level deep from SKILL.md; reference files over 100 lines
  get a table of contents; forward slashes in paths.
- **Claude Code skills docs** (code.claude.com): frontmatter keys Claude Code supports; the
  skill listing truncates `description` plus `when_to_use` at 1,536 characters; `synced` is
  a reserved folder name; `name` defaults to the folder name when omitted.
- **Claude Code plugin marketplace reference**: `name`, `owner`, `plugins` required; each
  entry needs `name` and `source`; relative sources start with `./` and never contain `..`;
  an entry whose source is `./` can list `skills` to load only those folders; plugin names
  starting `claude-` or `anthropic-` fail `claude plugin validate`.
- **Repo conventions** (not from Anthropic): the `--help` check, the Gotchas warning, the
  README table check and the sibling-import check.
- **Not verified**: the Agent Skills base spec at agentskills.io could not be fetched when
  these checks were written. The hyphen rule in SC002 (no leading, trailing or consecutive
  hyphens) comes from memory of that spec and is only a warning for that reason.

## Per-skill checks

### SC001 SKILL.md exists and its frontmatter parses
**Why:** Without a parseable `---` block on line 1 the skill is not loaded at all.
**Fix:** The file must be named exactly `SKILL.md`. Start with `---`, end the block with
`---`. Quote values containing `: ` or starting with a special character, or use a folded
scalar (`description: >-`).

### SC002 name is present and valid
**Why:** The name is the skill's identifier. claude.ai uploads and the Skills API require it.
**Fix:** Kebab-case, at most 64 characters, no `anthropic` or `claude`.

### SC003 name matches the folder name
**Why:** A mismatch makes the skill hard to find, and installs and the marketplace entry key
off the folder. `synced` is reserved by Claude Code.
**Fix:** Make the folder and `name` identical.

### SC004 description is present and valid
**Why:** The description is the only text Claude sees when deciding to load a skill.
**Fix:** Non-empty, at most 1,024 characters, no `<tags>`. A YAML value that is not a string
(a number, a list, `null`) is an error: quote it.

### SC005 description fits the skill listing cap
**Why:** Claude Code truncates `description` plus `when_to_use` at 1,536 characters in the
skill listing, so a long tail never reaches Claude.
**Fix:** Put trigger phrases first and cut the rest.

### SC006 description says what the skill does and when to use it
**Why:** Descriptions that only say what a skill is rarely trigger. This is a **heuristic**:
it looks for cue phrases such as "use when", "when the user", "whenever", "trigger" and
"user asks", and for at least four words before the first cue. A bare "if" is deliberately
not a cue. It is only a warning.
**Fix:** "Does X. Use when the user asks to ...". If the description already says both in
other words, ignore the warning.

### SC007 description is written in the third person
**Why:** The description is injected into the system prompt; mixed point of view hurts
discovery. Text inside quotes is ignored, so `"check my skills"` is fine.
**Fix:** "Checks skills ..." not "I check skills ..." or "Use this to check your skills".

### SC008 frontmatter keys are portable
**Why:** Claude Code accepts extra keys such as `when_to_use`, `disable-model-invocation`,
`allowed-tools`, `model`, `context`, `paths` and `hooks`. claude.ai uploads and the Skills
API only accept `name`, `description`, `license`, `compatibility`, `metadata` and
`allowed-tools`, and **reject** anything else with a hard error.
- **info:** the key is a Claude Code key. Fine in a plugin or personal skill; remove it
  before uploading to claude.ai.
- **warning:** the key is unknown to both. Probably a typo. Custom data goes under `metadata`.
- **warning:** `compatibility` longer than 500 characters.

### SC009 body is within the line limit
**Why:** Anthropic recommends keeping the body under 500 lines; the whole body is loaded
into context when the skill triggers. Change the limit with `--max-lines`.
**Fix:** Move detail to `references/*.md` and link it from SKILL.md with a line saying when
to read it.

### SC010 every referenced path exists
**Why:** A path to a missing script or reference makes Claude fail partway through a task.
Checked: `scripts/...`, `references/...`, `assets/...` and any other top-level folder of the
skill, plus relative markdown links. `${CLAUDE_SKILL_DIR}/` and `skills/<name>/` prefixes are
stripped first. Mentions with placeholders (`scripts/<name>.py`, `*`, `{}`) are skipped.
Also warns on backslash paths and on links that leave the skill folder.
**Fix:** Create the file, correct the path or delete the mention.

### SC011 no files in the folder go unreferenced
**Why:** An unreferenced file is dead weight that Claude never finds. A file counts as
referenced if SKILL.md names it (or its folder), or if a referenced file imports or names it
(for example a helper module). `README.md`, `LICENSE*`, `runs.log` and hidden files are
exempt.
**Fix:** Link it from SKILL.md or delete it.

### SC012 has a Gotchas section
**Why:** A short list of the mistakes Claude actually makes is the highest-value part of a
skill. Looks for a heading containing "Gotchas" (any level).
**Fix:** Add `## Gotchas` with 3 to 6 concrete bullets.

### SC013 scripts have a shebang or run with python
**Why:** Claude has to know how to start a script. A `.py` file passes if it parses; a
missing shebang is info only. Any other script type needs a shebang. Files starting with
`_` are treated as helper modules and are only parsed.
**Fix:** Add `#!/usr/bin/env python3` (or bash) as line 1; fix syntax errors.

### SC014 scripts answer --help
**Why:** `--help` is how Claude (and you) learn a script's flags without reading its source.
The check **runs** each non-helper `.py` script as `python script --help` with a 10 second
timeout and requires exit 0 and some output. Use `--no-exec` for untrusted skills; the check
is then skipped. Non-Python scripts are never run.
**Fix:** Parse arguments first with `argparse` so that `--help` prints usage and exits
before any work.

### SC015 listed in marketplace.json
**Why:** Each skill is its own plugin in `.claude-plugin/marketplace.json`, otherwise it
cannot be installed from the marketplace. The entry's `name` must equal the folder and it
must point at the skill: either `"source": "./skills/<name>"`, or `"source": "./"` with
`"skills": ["./skills/<name>"]` so only that skill loads.
**Fix:** Add or correct the entry.

### SC016 listed in the README skills table
**Why:** The README table is the repo's index. Any README table row that contains the skill
name as a whole word counts.
**Fix:** Add `| [`name`](skills/name/SKILL.md) | What it does |`.

### SC017 no imports from sibling skill folders
**Why:** Skills are installed one at a time. Importing from, or reading files of, another
skill breaks when only one is installed. Detects Python imports whose top-level module is
a sibling folder name (hyphens as underscores), and `../<sibling>` or `skills/<sibling>`
paths in `.py`, `.sh` and `.md` files.
**Fix:** Copy what you need into this skill.

### SC018 long reference files have a table of contents
**Why:** Claude may read only the first lines of a long file; a contents list shows it the
full scope. Applies to `references/**/*.md` over 100 lines.
**Fix:** Add a `## Contents` list near the top.

## Repository checks

### SC100 marketplace.json is valid
Checks: file exists and is JSON; `name`, `owner.name` and `plugins` present; every entry has
a `name` and a `source`; no duplicate names; relative sources start with `./` and have no
`..`; plugin names do not start with `claude-` or `anthropic-`; at least one skill exists.

### SC101 every marketplace entry has a skill folder
An entry whose name has no matching `skills/<name>/` folder is a warning (a renamed or
deleted skill that was left behind).

## Trigger checks

Run `scripts/check_triggers.py`. Each skill may have `tests/triggers.yaml`:

```yaml
should_trigger:
  - "check my skills"
should_not_trigger:
  - "write a Python function that parses YAML"
```

- **tested:** each prompt is sent through `claude -p --output-format stream-json --verbose
  --max-turns 1 --plugin-dir <wrapper plugin containing only this skill>` and the stream
  is searched for a `Skill` tool call. The skill shows up as `skilltrial:<name>`. The
  `init` event lists loaded skills, so a skill that failed to load is reported as an error
  and not as a miss. With `--max-turns 1` claude exits non-zero with `error_max_turns`;
  that is expected.
- **judged:** if `claude` is missing, or the first headless call fails, nothing is run. The
  script prints the description and the prompts; you judge each one and label it
  **judged**.
- **flaky prompts:** an entry in either list may be a mapping `{prompt: "...", flaky: true}`
  (only the keys `prompt` and `flaky` are allowed; `flaky` must be a boolean). Flaky prompts
  run 3 times by default and the result is a majority vote (the skill must be invoked in more
  than half of the runs). Other prompts run once. An explicit `--runs N` applies to every
  prompt. The report marks them `(flaky)` and the Triggered column shows the count, e.g. 2/3.
  Use it for a prompt whose repeat runs disagree, not to hide a consistent miss.
- A should-trigger prompt that does not trigger, or a should-not prompt that does, is a
  **miss**. Misses lead to a proposed new description, shown as a diff and never applied
  without the user's approval.
- Limits: a single run is noisy (use `--runs 3`); only this repo skill is added, but
  skills already installed in your Claude Code (personal, project and plugin skills) still
  load and can win a prompt. That is realistic, but results depend on your setup, and
  another installed skill taking a should-trigger prompt shows up as a miss with
  "instead: <skill>".

## Run log

Each lint run appends `date skills=<names> errors=N warnings=N result=PASS|FAIL` to
`runs.log` next to SKILL.md. The file is git-ignored. `--no-log` skips it and `--log-file`
changes the path.
