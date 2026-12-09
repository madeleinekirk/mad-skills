# Re-record with: vhs docs/demo.tape   (run from the repo root; needs .venv set up, see README)
Output docs/demo.gif

Set Shell "bash"
Set FontSize 20
Set Width 1200
Set Height 640
Set Padding 20
Set Theme "Dracula"
Set TypingSpeed 40ms
Set Framerate 12

Hide
Type "export PS1='$ ' && clear" Enter
Type "L='.venv/bin/python skills/skill-check/scripts/lint_skills.py --no-log --no-exec'" Enter
Type "clear" Enter
Show

# 1. Lint every skill: PASS
Type "# 1. Lint all skills" Enter
Type "$L | grep -E 'Overall|^## '" Enter
Sleep 4s
Type "clear" Enter

# 2. A skill whose SKILL.md is named skill.md (macOS is case-insensitive) fails SC001
Type "# 2. Rename SKILL.md to skill.md in a temp copy" Enter
Type "T=$(mktemp -d) && mkdir $T/skills && cp -R skills/repo-preflight $T/skills/" Enter
Type "mv $T/skills/repo-preflight/SKILL.md $T/skills/repo-preflight/skill.md" Enter
Type "$L --root $T --skill repo-preflight | grep -E 'Overall|SC001'" Enter
Sleep 5s
Type "clear" Enter

# 3. Clean up
Type "# 3. Clean up" Enter
Type "rm -rf $T && ls $T 2>&1 | head -1" Enter
Sleep 3s
