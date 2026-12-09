# Re-record with: vhs docs/demo.tape   (run from the repo root; needs .venv set up, see README)
# Fictional data only: the Alex Rivera profile template and the good-case test fixture.
# The scripts print plain Markdown, so the colours below come from grep, not from the scripts.
Output docs/demo.gif

Set Shell "bash"
Set FontSize 26
Set Width 1400
Set Height 420
Set Padding 24
Set Theme "Dracula"
Set TypingSpeed 40ms
Set Framerate 12

# Hidden setup: short helper commands and temp files, so the visible commands stay short.
Hide
Type "export PS1='$ ' GREP_COLOR= && D=$(mktemp -d) && mkdir -p $D/skills" Enter
Type "F=tests/fixtures/job_tailor/good/resume-bullets.md" Enter
Type "cp $F $D/good.md && sed 's/^- Cut the monthly close.*/- Cut costs by 40% across the data platform./' $F > $D/bad.md" Enter
Type `red() { GREP_COLORS='mt=01;31' grep --color=always -E "$1|$"; }` Enter
Type `green() { GREP_COLORS='mt=01;32' grep --color=always -E "$1|$"; }` Enter
Type "provenance() { .venv/bin/python skills/job-tailor/scripts/check_provenance.py --profile skills/job-tailor/references/profile-template.md --bullets $1 | grep -E '^# |verified|[|] error' | sed 's/ | resume-bullets.md//' | red 'FAIL|\berror\b' | green 'PASS'; }" Enter
Type "skillcheck() { .venv/bin/python skills/skill-check/scripts/lint_skills.py --no-log --no-exec --root $D --skill repo-preflight | grep -E 'Overall|SC001' | sed 's/[*][*]//g' | red 'FAIL|SC001'; }" Enter
Type `say() { printf '\e[1;35m%s\e[0m\n' "$*"; }`  Enter
Type "cp -R skills/repo-preflight $D/skills/ && S=$D/skills/repo-preflight && clear" Enter

# 1. Title, echoed in bold magenta by the hidden helper say()
Show
Type `say mad-skills: tested Claude Agent Skills` Enter
Sleep 2s
Hide
Type "clear" Enter
Show

# 2. job-tailor: a resume bullet with an invented number is an error
Type "grep 40% $D/bad.md" Enter
Sleep 1500ms
Type "provenance $D/bad.md" Enter
Sleep 2s
Hide
Type "clear" Enter
Show

# 3. The honest bullet, from the profile, passes
Type "provenance $D/good.md" Enter
Sleep 2s
Hide
Type "clear" Enter
Show

# 4. skill-check: SKILL.md renamed to skill.md fails SC001, even on macOS
Type "mv $S/SKILL.md $S/skill.md" Enter
Type "skillcheck" Enter
Sleep 2s
Hide
Type "rm -rf $D" Enter
Show
