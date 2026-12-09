# site-audit checks

Every finding printed by `scripts/audit.py` has an ID. This file says what each check looks
at, why it matters and how to fix it.

## Contents

- [Severity and exit codes](#severity-and-exit-codes)
- [What is crawled](#what-is-crawled)
- [SA000 site could not be audited](#sa000-site-could-not-be-audited)
- [Links SA001 to SA004](#links)
- [Accessibility SA010 to SA016](#accessibility)
- [Metadata SA020 to SA026](#metadata)
- [Weight SA030 and SA031](#weight)
- [SA090 skipped and unverified](#sa090-skipped-and-unverified)
- [Run log](#run-log)

## Severity and exit codes

| Level | Meaning | Effect on exit code |
|---|---|---|
| error | A broken page, link or accessibility barrier | exit 1 |
| warning | An SEO, polish or weight problem, or an external link that looks dead | none |
| info | Skipped or unverified (SA090), nothing to fix | none |

Exit 2 means bad usage (no target, both `--url` and `--dir`, an unknown check ID, a missing
folder, `--max-pages` below 1). Select checks with `--only SA001,SA010` or `--skip SA004`.

## What is crawled

- **Same site only.** A page is crawled if its host and port equal the start URL's. A start
  URL that redirects to another host (example.com to www.example.com) makes that host the site.
- **Polite.** `--max-pages` (default 50), robots.txt (including `Crawl-delay`, capped at 10
  seconds), 0.5 seconds between requests to one host (`--delay`), a User-Agent that names
  site-audit and says it is read-only, and a 10 second timeout (`--timeout`).
- **Read-only.** Only GET and HEAD. Forms are never submitted. A link whose path or query
  contains logout, signout, delete, remove or unsubscribe is never requested, internal or
  external; it is listed under SA090.
- **Redirects** are followed up to 5 hops; a longer chain counts as broken.
- **`--dir`** serves the folder under a pseudo origin and reads files; no requests are made
  to the site, but external links are still checked over HTTP unless `--no-external`.

## SA000 site could not be audited

**Severity:** error. **Why:** an audit that looked at nothing must not read as PASS. It is
raised when the start URL cannot be fetched, robots.txt forbids it (or could not be read:
401, 403, 5xx), the start page is not HTML, or the folder has no `index.html`.
**Fix:** check the address or folder; for robots.txt, audit a site you control or fix the file.

## Links

### SA001 broken internal link
**Severity:** error. **Why:** visitors and search engines hit a dead end. **Fix:** point the
`href` at an existing page, or remove the link. In `--dir` mode names are case-sensitive.

### SA002 broken internal image
**Severity:** error. **Why:** a missing image leaves a broken icon and loses its alt text's
context. **Fix:** correct the `src` or add the file.

### SA003 linked file does not resolve
**Severity:** error. **Why:** a PDF or download that 404s is a promise the page breaks.
Applies to internal links whose path ends in pdf, doc(x), xls(x), ppt(x), csv, zip, txt and a
few other file types. **Fix:** upload the file or update the link.

### SA004 broken external link or image
**Severity:** warning. **Why:** other sites move; it is worth knowing but not your page's
fault. HEAD first, then GET if HEAD is refused (403, 405, 501), then one retry on a network
error. Warns on 404, 410, other 4xx, 5xx, redirect chains over 5 hops, DNS failures and
timeouts. **Not a warning:** 999, 403 and 429 are reported as unverified under SA090 (see
below). Skipped entirely with `--no-external`. **Fix:** update or remove the link.

## Accessibility

### SA010 image without alt
**Severity:** error. **Why:** screen readers announce the file name instead. **Fix:** add
`alt="short description"`; use `alt=""` for a purely decorative image (that passes, as does
`role="presentation"`).

### SA011 html element without lang
**Severity:** error. **Why:** screen readers pick the wrong pronunciation rules. **Fix:**
`<html lang="en">`.

### SA012 form input without a label
**Severity:** error. **Why:** assistive technology cannot name the field, and the click
target is smaller. Hidden, submit, reset, button and image inputs are not checked, and neither is a field that
is itself hidden (`aria-hidden="true"`, the `hidden` attribute or inline `display:none`, as
spam-trap fields are); those are counted under SA090. A field inside a hidden wrapper is still
checked. **Fix:**
`<label for="id">`, a wrapping `<label>`, `aria-label` or `aria-labelledby`.

### SA013 skipped heading level
**Severity:** warning. **Why:** the outline jumps (h2 then h4). **Fix:** use the next level
and style it with CSS.

### SA014 no h1
**Severity:** warning. **Why:** the page has no main heading for navigation and search.
**Fix:** add one `<h1>`.

### SA015 vague or empty link text
**Severity:** warning. **Why:** a list of links read out of context ("click here", "read
more", "here", "learn more") says nothing. A link with no text and no `aria-label` is flagged
too; an image's alt text counts as link text. **Fix:** describe the destination.

### SA016 low color contrast
**Severity:** warning. **Why:** text under 4.5:1 against its background is hard to read.
**Limit:** only colors that can be read from the page text are checked: an element's inline
`style`, or a `<style>` rule, that sets both `color` and a background (hex, `rgb()`, `rgba()`
with alpha 1, or a common color name). One-sided rules, `var()`, `hsl()`, gradients, linked
stylesheets and inherited colors are reported under SA090 as not checked. Full contrast
checking needs a browser. Large text only needs 3:1, so a pair between 3:1 and 4.5:1 on large
text can be a false positive. **Fix:** darken the text or lighten the background.

## Metadata

### SA020 missing or empty title
**Severity:** error. **Why:** the tab, bookmark and search result have no name. **Fix:**
`<title>Page | Site</title>` in `<head>`.

### SA021 duplicate title across pages
**Severity:** warning (never fails the audit). **Why:** search results and tabs cannot tell
the pages apart; it is an SEO issue, not a broken page. Needs at least two pages.
**Fix:** give each page its own title.

### SA022 missing meta description
**Severity:** warning. **Why:** search engines invent a snippet. **Fix:** `<meta
name="description" content="...">`.

### SA023 missing Open Graph title or image
**Severity:** warning. **Why:** shared links show no title or preview image. **Fix:** add
`og:title` and `og:image` meta tags.

### SA024 missing canonical link
**Severity:** warning. **Why:** duplicate URLs split search ranking. **Fix:** `<link
rel="canonical" href="https://...">`.

### SA025 missing favicon
**Severity:** warning. **Why:** browsers request /favicon.ico and show a blank icon. Passes
if the page links an icon or `/favicon.ico` exists. **Fix:** add `<link rel="icon">` and the
file.

### SA026 missing viewport
**Severity:** warning. **Why:** phones render the page at desktop width. **Fix:** `<meta
name="viewport" content="width=device-width, initial-scale=1">`.

## Weight

### SA030 page over 2 MB in total
**Severity:** warning. **Why:** slow on mobile data. The total is the HTML plus the same-site
images, stylesheets and scripts it references, each counted once. External resources are not
sized. **Fix:** compress or lazy-load images, drop unused scripts.

### SA031 image over 500 KB
**Severity:** warning. **Why:** usually an unresized photo. **Fix:** resize to its display
size and use WebP or AVIF.

## SA090 skipped and unverified

**Severity:** info. Nothing is skipped silently. The report lists:

- **Unverified external links:** "unverified (site blocks automated checks)" for HTTP 999
  (LinkedIn), 403 and 429. These sites refuse crawlers even when the link works, so the
  script cannot tell. Open them by hand. A 403 is retried once with GET; 429 and 999 are not
  retried (that would be rude).
- Pages not crawled because of robots.txt or the page cap, and links not followed because
  they look like logout or delete actions.
- `--no-external`, `--only` and `--skip` (which checks did not run), SA021 with one page.
- mailto:, tel:, javascript: and data: links, which cannot be checked.
- Contrast pairs that cannot be read from the CSS text.
- Hidden form fields that SA012 did not check.
- Each unverified link is listed once for the whole site, with the pages that link to it.
- In `--dir` mode: that robots.txt and the delay do not apply.

## Run log

Each run appends `date target=<url or folder> pages=N errors=N warnings=N result=PASS|FAIL`
to `runs.log` next to SKILL.md. The file is git-ignored and the target has no query string or
credentials. `--no-log` skips it and `--log-file` changes the path.
