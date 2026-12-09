# site-audit

Audits a website, or a folder of built HTML, before you publish it: broken links and images,
accessibility basics, SEO metadata and page weight. It prints a Markdown report grouped by page
with the exact fix for each finding and an overall PASS or FAIL. It is read-only: it never edits
your site, never submits a form and never follows logout or delete links.

## Install

As a Claude Code plugin from this repo's marketplace:

```text
/plugin marketplace add madeleinekirk/mad-skills
/plugin install site-audit@mad-skills
```

Or as a personal skill (symlinked, so edits in the repo take effect immediately):

```bash
mkdir -p ~/.claude/skills
ln -s "$PWD/skills/site-audit" ~/.claude/skills/site-audit
```

## Use it

Say any of these:

- "audit my website before I publish it"
- "check https://example.com for broken links"
- "review this page for accessibility and SEO"

## Use it without Claude

Python 3.11+, standard library only:

```bash
python3 skills/site-audit/scripts/audit.py --url https://example.com        # crawl a site
python3 skills/site-audit/scripts/audit.py --dir ./public                   # built HTML folder
python3 skills/site-audit/scripts/audit.py --url https://example.com --max-pages 100 --no-external
python3 skills/site-audit/scripts/audit.py --dir ./public --only SA001,SA010 --json
python3 skills/site-audit/scripts/audit.py --dir ./public --skip SA004 --no-log
```

Exit 0 = PASS (warnings allowed), 1 = at least one error, 2 = bad usage. Other flags:
`--delay` (seconds between requests to one host, default 0.5), `--timeout`, `--log-file`.

## How it crawls

Same-site pages only, at most 50 by default, honouring robots.txt (and its `Crawl-delay`), with
a delay between requests and a User-Agent that says what it is. Only GET and HEAD requests. A
link that looks like logout, delete or unsubscribe is never requested.

## Checks

| ID | Check | Severity |
|---|---|---|
| SA000 | Site could not be audited (start page unreachable, blocked by robots.txt, no index.html) | error |
| SA001 | Broken internal link | error |
| SA002 | Broken internal image | error |
| SA003 | Linked PDF or other file does not resolve | error |
| SA004 | Broken external link (dead, 5xx, DNS failure, timeout); skip with `--no-external` | warning |
| SA010 | Image without `alt` | error |
| SA011 | `<html>` without `lang` | error |
| SA012 | Form input without a label | error |
| SA013 | Skipped heading level | warning |
| SA014 | No `<h1>` | warning |
| SA015 | Vague or empty link text ("click here") | warning |
| SA016 | Low color contrast, for colors set inline or in simple CSS rules only | warning |
| SA020 | Missing or empty `<title>` | error |
| SA021 | Duplicate `<title>` across pages | warning |
| SA022 | Missing meta description | warning |
| SA023 | Missing Open Graph title or image | warning |
| SA024 | Missing canonical link | warning |
| SA025 | Missing favicon | warning |
| SA026 | Missing viewport meta | warning |
| SA030 | Page over 2 MB in total | warning |
| SA031 | Image over 500 KB | warning |
| SA090 | Skipped or unverified, never silent | info |

Why each one matters and how to fix it: [`references/checks.md`](references/checks.md).

Two limits to know. **Contrast** needs a browser for a full answer: only colors written in the
page's inline styles or `<style>` rules are read, and everything else is reported as not
checked. **Bot-blocked links**: sites such as LinkedIn answer crawlers with 999, 403 or 429
even when the link works, so those are listed as "unverified (site blocks automated checks)"
under SA090 and never counted as broken.

## Tests

`tests/triggers.yaml` holds prompts that should and should not load this skill; run them with
skill-check's `check_triggers.py`. The unit tests build fixture sites in a temporary folder,
serve them from a local `http.server`, and never touch the real network.
