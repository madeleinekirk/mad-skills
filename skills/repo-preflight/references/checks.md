# repo-preflight checks

Every finding printed by `scripts/preflight.py` has an ID. This file says what each check
looks at, why it exists and how to fix a failure.

## Contents

- [Severity](#severity)
- [Skipped checks](#skipped-checks)
- [RP001 to RP004: tools](#rp001-to-rp004-tools)
- [RP005 secrets](#rp005-secrets)
- [RP006 to RP008: hygiene](#rp006-to-rp008-hygiene)
- [RP009 and RP010: README](#rp009-and-rp010-readme)
- [Keeping this repo's own scan clean](#keeping-this-repos-own-scan-clean)
- [Run log](#run-log)

## Severity

| Level | Checks | Effect on exit code |
|---|---|---|
| error | RP001 to RP005 failures, RP008, RP010 | exit 1 |
| warning | RP006, RP007, RP009, and "configured but not installed" for RP001 to RP004 | none |

## Skipped checks

A check that does not apply is reported as `skipped (<reason>)`, never dropped. Reasons:
`not configured` (nothing to run), `not a git repo`, `no README`, `no base ref`, `nested run`
(pytest is already running this preflight) and `excluded by flags` (`--only` or `--skip`).
A skip means nothing was verified for that area.

## RP001 to RP004: tools

Tools are looked up in the repo's `.venv`, then next to the running Python, then on `PATH`.
If a tool is configured but cannot be found, the check is a **warning** that says how to
install it.

### RP001 ruff check
**Runs when:** a ruff config exists (`[tool.ruff]` in pyproject.toml, `ruff.toml`,
`.ruff.toml`) or ruff is installed. **Why:** lint errors fail CI. **Fix:** `ruff check --fix .`
and review the diff; some fixes are unsafe.

### RP002 ruff format --check
**Runs when:** same as RP001. **Why:** unformatted files fail a format check in CI.
**Fix:** `ruff format .`

### RP003 type check
**Runs when:** mypy is configured (`[tool.mypy]`, `mypy.ini`, `.mypy.ini`, `[mypy]` in
setup.cfg or tox.ini) or pyright is (`[tool.pyright]`, `pyrightconfig.json`). It never runs
on installed-only tools, because unconfigured type checking produces noise. **Fix:** fix the
reported types, or narrow the config.

### RP004 pytest
**Runs when:** a `test_*.py` or `*_test.py` file exists. Exit code 5 (nothing collected) is a
warning. **Fix:** `pytest -x -q` stops at the first failure.

## RP005 secrets

Scans staged content (the index) and every tracked file. Uses gitleaks if it is installed,
otherwise the built-in scanner in `scripts/scan_secrets.py`; a gitleaks failure falls back to
the built-in one with a note. Built-in rules:

| Rule | Looks for |
|---|---|
| `anthropic-api-key` | the `sk-ant-` prefix followed by 20 or more key characters |
| `openai-api-key` | `sk-`, optionally `proj-`, `svcacct-` or `admin-`, then 32 or more mixed-case or digit characters |
| `aws-access-key-id` | `AKIA` or `ASIA` plus 16 upper-case letters or digits |
| `aws-secret-access-key` | an `aws_secret_access_key` assignment with a 40-character value |
| `github-token` | `ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_` or `github_pat_` tokens |
| `private-key` | a PEM private key header line |
| `env-file` | a tracked `.env` or `.env.*` file (`.env.example`, `.sample`, `.template` are fine) |

**Masking:** a secret is never printed in full, in the report, the JSON or the log. All but
the last 4 characters become `*` (at most 12 stars are shown). A private key shows no value.
**Fix:** remove the secret from the file, **rotate it** (it is exposed once pushed, and
deleting it from the latest commit does not remove it from history), and read it from an
environment variable. For a `.env` file: `git rm --cached .env` and add it to `.gitignore`.

**Allowing a deliberate fake:** put `preflight: allow-secret` anywhere on the same line (in
a comment). The finding is then suppressed, but the report lists it as `allowed (N
suppressed)` so an exception is never invisible. The marker cannot suppress a committed `.env`
file; use `.env.example` for a template.

## RP006 to RP008: hygiene

### RP006 large files (warning)
A tracked file over 5 MB. **Why:** big binaries bloat every clone forever. **Fix:** `git rm
--cached <file>`, then use Git LFS or keep it out of the repo.

### RP007 tracked files that .gitignore should cover (warning)
Tracked paths under `.venv/`, `venv/`, `__pycache__/`, `.pytest_cache/`, `.ruff_cache/`,
`.mypy_cache/` or `node_modules/`; `*.pyc`, `.DS_Store` and `.env*` files; and anything that
`git ls-files -ci --exclude-standard` reports as matching a current ignore rule. Grouped by
folder. **Fix:** `git rm -r --cached <path>` and add the pattern to `.gitignore`.

### RP008 merge conflict markers (error)
A line starting with seven `<` characters and a space, followed later by a line of exactly
seven `=` and a line starting with seven `>` characters. Requiring all three avoids
false hits on Markdown and reStructuredText underlines. **Fix:** resolve the conflict.

## RP009 and RP010: README

### RP009 README freshness (warning)
Compares the working tree with the merge base of `HEAD` and the first of `origin/main`,
`origin/master`, `main`, `master`. Warns when a non-test `.py` file changed and no file named
`README*` did. **Fix:** update the README if behavior, flags or setup changed. Ignore it
if they did not.

### RP010 README references exist (error)
Reads the root `README.md` and checks file paths in link targets, inline code and fenced
blocks. A path counts if it exists relative to the repo root, if it is a bare filename that
exists anywhere in the repo, or if git ignores it (generated files). Skipped: URLs, absolute
and `~` paths, placeholders (`<name>`, `*`, `$VAR`), domain-like paths and `.venv/`. A path
without a file extension is checked only when its first folder exists, so `owner/repo` is
not mistaken for a file. Inside fenced blocks only paths with a file extension are checked.
**Fix:** create the file, correct the path or remove the reference.

## Keeping this repo's own scan clean

The test fixtures contain obviously fake secrets, and this repo is scanned by RP005 in CI.
Two measures keep that quiet:

1. Fixture repos are built in `tmp_path` at run time, and the fake values in the test source
   are assembled from pieces (for example `"sk-ant-" + "FAKE" * 8`), so no complete token
   and no conflict marker exists as a literal in any tracked file.
2. A line that must hold a complete fake value can carry the `preflight: allow-secret`
   marker. It shows up under "allowed (N suppressed)", never silently.

`tests/test_scan_secrets.py` scans this repo and fails if a fixture leaks a match.

## Run log

Each run appends `date root=<folder> errors=N warnings=N skipped=N ran=<IDs> result=PASS|FAIL`
to `runs.log` next to SKILL.md. The file is git-ignored. `--no-log` skips it and `--log-file`
changes the path. It never contains findings or secrets.
