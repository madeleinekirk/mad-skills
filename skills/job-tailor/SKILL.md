---
name: job-tailor
description: Tailors a job application to one specific posting using the user's own profile. Writes a requirement-by-requirement fit analysis that quotes the posting, 5 to 8 tailored resume bullets, a cover letter draft under 350 words and a keyword coverage report, checks that nothing in them is invented, and logs the application in a tracker. Use when the user pastes or links a job posting and asks to tailor their resume, write a cover letter, check if they are a fit, or prep an application. Not for general resume advice with no posting, for writing about someone else, or for repo checks (that is repo-preflight).
---

# job-tailor

You write the four documents; three scripts do the deterministic checks. The scripts need
Python 3.11+ (standard library only) and support `--help`. Everything personal stays outside
the repo: the profile and the outputs live in the user's home folder.

## The honesty rule

Never invent experience, skills, employers, schools, dates or numbers. Every fact in the
bullets and the letter must come from the profile. A requirement the profile does not cover
is a **gap**: report it as one, and add an honest framing only if the profile really has
something related (coursework, a project). No framing available means say so.

## Workflow

1. **Profile.** Use `$JOB_TAILOR_PROFILE`, else `~/.config/job-tailor/profile.md`. If it is
   missing, create it with the user: read [references/profile-template.md](references/profile-template.md)
   for the structure (it is a fictional person, never use its facts), ask for contact
   details, summary, each role with employer, dates and real numbers, education, skills and
   projects, plus what they do not have. Write the file to that path (create the folder,
   `chmod 600`), never into the repo or the working directory, and tell the user where it is.
2. **Posting.** Take pasted text, a file, or a URL (fetch it; if that fails, ask the user to
   paste the text, never guess it). Note the company, role title and link.
3. **Output folder.** Run
   `python3 "${CLAUDE_SKILL_DIR}/scripts/tracker.py" outdir --company "<company>" --role "<role>"`.
   It creates `<company>-<role>` under `$JOB_TAILOR_OUT` or `~/Documents/job-applications`,
   prints the path, and refuses a folder inside a git repo. Save the posting text there as
   `posting.md`.
4. **fit.md.** List 6 to 12 key requirements. For each requirement:
   - quote the exact posting line as a blockquote, word for word, so the user can check it;
   - cite the profile evidence (role and bullet), or write "no evidence";
   - rate it **strong**, **partial** or **gap**, and for a gap give the honest framing if
     one exists.
   End with an overall fit (strong, partial or weak) and 3 to 4 sentences of why.
5. **resume-bullets.md and cover-letter.md.** Read
   [references/writing-guide.md](references/writing-guide.md) first. 5 to 8 bullets,
   reordered and reworded from real profile bullets; a letter under 350 words.
6. **Check.** Run, from anywhere:
   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/check_provenance.py" --posting <dir>/posting.md --dir <dir>
   python3 "${CLAUDE_SKILL_DIR}/scripts/keyword_coverage.py" --posting <dir>/posting.md --dir <dir> --out <dir>/keywords.md
   ```
   Add `--profile <path>` if the profile is not at the default location. Provenance exit 1
   means an error (a number, date, employer, school or name in neither the profile nor the
   posting) or a length limit: fix the document and rerun until it exits 0. Items reported
   "from posting" are references to the job: fine in the letter, a warning in the bullets,
   where you should remove them unless the profile has them too. Never fix an error by
   adding the fact to the profile. Keywords marked `unused` can be worked in if true; a
   `gap` keyword is never added.
7. **Tracker.** Append a row:
   `python3 "${CLAUDE_SKILL_DIR}/scripts/tracker.py" add --company "<c>" --role "<r>" --link "<url or empty>" --fit strong|partial|weak`
   (status defaults to `drafted`). If a Notion connector is available, offer once to also add
   the application to the user's "Get a Job" Notion tracker, and only do it after a yes.
   Without Notion, skip this silently.
8. **Report.** Give the folder path, the overall fit, the gaps, the provenance result and
   anything the user should read themselves (see Gotchas).

Trigger prompts for this skill are in `tests/triggers.yaml` and run with skill-check's
`check_triggers.py`.

## Gotchas

- Never write personal details into the repo or the current directory. The profile and the
  outputs go to the home-folder paths above; the scripts refuse output folders inside a git
  repo, so do not work around that.
- The provenance check cannot verify claims written in words ("led a team", "owned the
  platform", "expert in", numbers spelled out like "three"). Passing it does not make the
  bullets true, so tell the user to read the bullets against their profile themselves.
- A name or number that appears only in the posting is allowed as a reference to the job,
  never as a claim about the user. In the bullets it is a warning to act on, not to ignore.
- If a script fails with `SyntaxError` or `ImportError` on `UTC`, `python3` is older than 3.11:
  run it with a newer interpreter, for example `.venv/bin/python` in the repo.
- If the posting URL needs a login or returns little text, ask for pasted text instead of guessing.
- A requirement stated in the posting more than once is still one requirement in fit.md.
- A gap that is the posting's top requirement belongs at the start of the fit summary, not
  buried in the middle.
