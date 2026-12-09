#!/usr/bin/env bash
# resolve-benchgate-merge.sh: resolve the shared-file conflicts when the skill-check branch is
# rebased onto a main that already contains benchgate-eval.
#
# WHY IT EXISTS
#   skill-check and benchgate-eval each created the same repo scaffolding (README.md,
#   .claude-plugin/marketplace.json, .gitignore, .github/workflows/ci.yml, pyproject.toml),
#   so whichever skill lands second conflicts on those five files.
#
# DIRECTION: THIS COPY IS FOR ONE ORDER ONLY (benchgate-eval merged first, skill-check second)
#   skill-check is now going to main FIRST, so this order will not happen as written. When
#   benchgate-eval merges later, the direction is reversed: benchgate-eval is the branch
#   being rebased, and main already has skill-check. This script then needs adapting:
#     - "ours" in a rebase is main, which now has skill-check; "theirs" (REBASE_HEAD) is the
#       benchgate-eval commit. Keep main's five files as this script does.
#     - Add benchgate-eval to main's files instead of skill-check: the marketplace.json
#       entry (source "./", skills ["./skills/benchgate-eval"]), the README table row, the
#       install line and the "### benchgate-eval" section (take it from REBASE_HEAD:README.md,
#       it runs up to "## Skills" end / "## Development").
#     - Drop the ci.yml and .gitignore edits (main already has the lint step and runs.log).
#     - pyproject.toml: main's version lacks benchgate's `known-first-party` isort list
#       ["_results", "run_eval", "compare_baseline"]; re-add it, or ruff's isort check on
#       benchgate's tests fails.
#     - The README anchors below ("| [`benchgate-eval`]", "## Development", the install and
#       pytest lines) must be re-pointed at skill-check's text. once() fails loudly if an
#       anchor is missing, before it changes anything in that file.
#   Rehearse it in a throwaway `git worktree` first; do not trust it blind.
#
# STATUS: as written, tested only in a rehearsal (skill-check rebased onto the benchgate-eval
#   branch): all 5 conflicts resolved, ruff clean, 150 tests passed, skill lint 0 errors.
#
# USAGE (only in that original order): inside a conflicted `git rebase origin/main` of the
#   skill-check branch, run `bash scripts/dev/resolve-benchgate-merge.sh`. It resolves the
#   five files, stages them and runs `git rebase --continue`.
set -euo pipefail
git checkout --ours -- README.md .claude-plugin/marketplace.json .gitignore \
  .github/workflows/ci.yml pyproject.toml
python3 - <<'EOF'
import json
import subprocess
from pathlib import Path

def edit(path, fn):
    p = Path(path); p.write_text(fn(p.read_text()))

def once(s, old, new):
    assert s.count(old) == 1, f"anchor not found exactly once: {old!r}"
    return s.replace(old, new)

# CI: add the lint step
edit(".github/workflows/ci.yml", lambda s: s if "lint_skills.py" in s else
     s.rstrip("\n") + "\n      - name: Lint skills\n        run: python skills/skill-check/scripts/lint_skills.py\n")

# .gitignore: keep the run log out of git
edit(".gitignore", lambda s: s if "runs.log" in s else
     s.rstrip("\n") + "\n\n# skill-check run history (local only)\nskills/*/runs.log\nruns.log\n")

# marketplace.json: owner and author "Madeleine Kirk", add the skill-check entry
mp = json.loads(Path(".claude-plugin/marketplace.json").read_text())
mp["owner"] = {"name": "Madeleine Kirk"}
for e in mp["plugins"]:
    e.setdefault("author", {"name": "Madeleine Kirk"})
if not any(e["name"] == "skill-check" for e in mp["plugins"]):
    mp["plugins"].append({"name": "skill-check", "source": "./", "description":
        "Lint every skills/*/SKILL.md against the Agent Skills rules and test whether "
        "sample prompts trigger each skill.", "version": "0.1.0",
        "author": {"name": "Madeleine Kirk"}, "category": "testing",
        "skills": ["./skills/skill-check"]})
Path(".claude-plugin/marketplace.json").write_text(json.dumps(mp, indent=2) + "\n")

# README.md: table row, install line, skill section, lint command
# my skill-check README section, taken from the commit being replayed (REBASE_HEAD)
mine = subprocess.run(["git", "show", "REBASE_HEAD:README.md"], capture_output=True,
                      text=True, check=True).stdout
SECTION = mine[mine.index("### skill-check"):mine.index("## Development")]

def readme(s):
    row = ("| [`skill-check`](skills/skill-check/SKILL.md) | Lints every `skills/*/SKILL.md` "
           "against the Agent Skills rules and repo conventions, and tests whether sample "
           "prompts would trigger each skill. |\n")
    lines = s.split("\n")
    i = max(k for k, l in enumerate(lines) if l.startswith("| [`benchgate-eval`]"))
    lines.insert(i + 1, row.rstrip("\n"))
    s = "\n".join(lines)
    s = once(s, "/plugin install benchgate-eval@mad-skills\n",
             "/plugin install benchgate-eval@mad-skills\n/plugin install skill-check@mad-skills\n")
    s = once(s, "## Development\n", SECTION + "## Development\n")
    return once(s, "pytest\nclaude plugin validate .",
                "pytest\npython skills/skill-check/scripts/lint_skills.py\nclaude plugin validate .")
edit("README.md", readme)
EOF
git add README.md .claude-plugin/marketplace.json .gitignore .github/workflows/ci.yml pyproject.toml
GIT_EDITOR=true git rebase --continue
