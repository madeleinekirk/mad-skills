---
name: site-audit
description: Audits a website or a folder of built HTML before publishing and reports PASS or FAIL as Markdown. Crawls same-site pages politely (50 pages by default, robots.txt respected, read-only) and checks broken links, images and files, accessibility basics (alt text, html lang, form labels, headings, link text, inline color contrast), SEO metadata (title, description, Open Graph, canonical, favicon, viewport) and page weight, and states every check it skipped. Use when the user asks to audit, check or review a website or web page before publishing, find broken links, or check accessibility or SEO of a site or URL. Not for designing or building a site or landing page, for checking a code repo before commit (that is repo-preflight), or for linting skills (that is skill-check).
---

# site-audit

One script does the work; you run it, show the Markdown report and help fix what it finds.
It needs Python 3.11+ and nothing else (standard library only) and supports `--help`. It is
read-only: it never modifies the site, never submits a form and never follows logout or
delete links.

## Workflow

1. **Get the target.** A URL (`--url`) or a folder of built HTML (`--dir`, for example a
   static site's output folder). Prefer `--dir` for a site that is not published yet.
2. **Run** it:
   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/audit.py" --url https://example.com [--max-pages 50] [--no-external] [--only SA001,SA010] [--skip SA004] [--json]
   python3 "${CLAUDE_SKILL_DIR}/scripts/audit.py" --dir ./public
   ```
   Show the report as is. Exit 0 = PASS (warnings allowed), 1 = at least one error, 2 = bad
   usage. Every finding has an ID such as `SA010`;
   [references/checks.md](references/checks.md) says why it matters and how to fix it.
3. **Explain, do not edit.** For each error say what it means and give the fix the report
   suggests. Change the user's site files only if they ask you to, and never the live site.
4. **Skipped is not passed.** The report ends with a "Skipped and unverified (SA090)" section.
   Say what it lists: pages blocked by robots.txt, the page cap, `--no-external`, contrast
   that needs a browser, and external links that block automated checks. Those links are
   unverified, not broken: tell the user to open them by hand.
5. **Log.** Every run appends one line to `runs.log` next to this file (git-ignored).

The helper modules are `scripts/_crawl.py` (fetching, robots.txt, crawl, link checks),
`scripts/_parse.py` (HTML extraction), `scripts/_checks.py` (the SA### checks) and
`scripts/_contrast.py` (colors); `audit.py` imports them, you do not run them. Trigger
prompts for this skill are in `tests/triggers.yaml` and run with skill-check's
`check_triggers.py`.

## Gotchas

- **Contrast is partial.** SA016 only reads colors set inline or in `<style>` rules where text
  and background colors are both given. Linked stylesheets, inherited and computed colors
  need a browser. A PASS on SA016 does not mean the site passes WCAG contrast.
- **Blocked is not broken.** LinkedIn and similar sites answer crawlers with 999, 403 or 429
  even when the link works. The script reports those as unverified under SA090 and never as
  SA004 warnings. Do not call them dead links. 404, 410, 5xx, DNS failures and timeouts are
  warnings.
- **External checks contact third-party sites.** Offer `--no-external` for a quick offline
  pass or when the user does not want other sites contacted. Crawl only sites the user owns
  or is allowed to audit.
- **`--dir` is not a server.** Links like `/about` resolve to `about.html` or
  `about/index.html`, names are matched case-sensitively (as on most hosts, even on macOS),
  and robots.txt, the delay and the User-Agent do not apply.
- **The page cap is a limit, not a verdict.** At 50 pages a large site is audited in part; the
  report says how many discovered pages were not crawled. Raise `--max-pages` deliberately.
- **A robots.txt that cannot be read (401, 403, 5xx) stops the crawl** with SA000, as a
  conservative crawler should. Say so; do not work around it.
- **Fragments (`#section`) and scripted links are not checked.** Links rendered by JavaScript
  do not exist for this crawler because pages are parsed, not run.
- In tests call `audit.main()` with `--no-log` or a temporary `--log-file`, never the default
  `runs.log`, and serve fixtures from a local server, never the real network.
