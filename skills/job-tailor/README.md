# job-tailor

Tailors a job application to one posting using your own profile. You get four files:

- `fit.md`: each key requirement, the exact posting line, your evidence, and a strong /
  partial / gap rating with an overall fit summary
- `resume-bullets.md`: 5 to 8 bullets reordered and reworded from your real experience
- `cover-letter.md`: a plain-language draft under 350 words
- `keywords.md`: the posting's keywords and whether your materials cover them

It never invents experience, skills, employers, dates or numbers. Gaps are reported as gaps.
Your profile and every output live outside the repo.

## Install

As a Claude Code plugin from this repo's marketplace:

```text
/plugin marketplace add madeleinekirk/mad-skills
/plugin install job-tailor@mad-skills
```

Or as a personal skill (symlinked, so edits in the repo take effect immediately):

```bash
mkdir -p ~/.claude/skills
ln -s "$PWD/skills/job-tailor" ~/.claude/skills/job-tailor
```

## Set up your profile

On first use Claude walks you through it. To do it by hand:

```bash
mkdir -p ~/.config/job-tailor
cp skills/job-tailor/references/profile-template.md ~/.config/job-tailor/profile.md
chmod 600 ~/.config/job-tailor/profile.md   # then replace the fictional content with yours
```

| Variable | Default | Meaning |
|---|---|---|
| `JOB_TAILOR_PROFILE` | `~/.config/job-tailor/profile.md` | your profile |
| `JOB_TAILOR_OUT` | `~/Documents/job-applications` | output root, also holds `tracker.csv` |

## Use it

Paste or link a posting and say "tailor my resume for this", "write a cover letter for this
role", "am I a fit for this?" or "prep my application". Outputs go to
`<output root>/<company>-<role>/` and a row is added to `tracker.csv` (date, company, role,
link, fit, status `drafted`). If a Notion connector is available, Claude offers to add the
application to your "Get a Job" tracker; Notion is never required.

## Use the scripts without Claude

```bash
python3 skills/job-tailor/scripts/check_provenance.py --posting posting.md --dir ./out
python3 skills/job-tailor/scripts/keyword_coverage.py --posting posting.md --dir ./out --out ./out/keywords.md
python3 skills/job-tailor/scripts/tracker.py add --company Acme --role "Data Engineer" --fit partial
```

`check_provenance.py` verifies that every number, date, employer, school and name in the
bullets and letter is in your profile. A name that is only in the posting (the target
company, their stack, "5+ years") is reported as "from posting": info in the letter, a
warning in the bullets. Anything in neither is an error and exits 1. It also enforces the
length limits. It cannot judge claims written in words, so read the bullets yourself.
