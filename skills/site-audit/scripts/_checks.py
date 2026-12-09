"""The SA### checks for site-audit. Helper module (leading underscore), imported by audit.py."""

from __future__ import annotations

import os
import re
import urllib.parse
from dataclasses import dataclass, field

import _contrast
import _crawl
import _parse
from _crawl import CrawledPage, LinkChecker, Note

# id -> (severity, short title). The order is the order checks run and print in.
CHECKS: dict[str, tuple[str, str]] = {
    "SA001": ("error", "broken internal link"),
    "SA002": ("error", "broken internal image"),
    "SA003": ("error", "linked file (PDF, document, archive) does not resolve"),
    "SA004": ("warning", "broken external link or image"),
    "SA010": ("error", "image without alt attribute"),
    "SA011": ("error", "html element without lang"),
    "SA012": ("error", "form input without a label"),
    "SA013": ("warning", "skipped heading level"),
    "SA014": ("warning", "no h1"),
    "SA015": ("warning", "vague or empty link text"),
    "SA016": ("warning", "low color contrast (inline styles and simple CSS rules only)"),
    "SA020": ("error", "missing or empty title"),
    "SA021": ("warning", "duplicate title across pages"),
    "SA022": ("warning", "missing meta description"),
    "SA023": ("warning", "missing Open Graph title or image"),
    "SA024": ("warning", "missing canonical link"),
    "SA025": ("warning", "missing favicon"),
    "SA026": ("warning", "missing viewport meta"),
    "SA030": ("warning", "page over 2 MB in total"),
    "SA031": ("warning", "image over 500 KB"),
}
# Not selectable: SA000 (site could not be audited, error) and SA090 (skipped or unverified, info).
PAGE_LIMIT = 2 * 1024 * 1024
IMAGE_LIMIT = 500 * 1024
MIN_CONTRAST = 4.5
VAGUE = {
    "click here", "here", "click", "read more", "more", "learn more", "more info", "link",
    "this link", "this page", "this", "details", "continue", "read on",
}  # fmt: skip


@dataclass
class Finding:
    id: str
    severity: str  # error | warning
    message: str
    fix: str


@dataclass
class PageReport:
    url: str
    findings: list[Finding] = field(default_factory=list)
    info: list[str] = field(default_factory=list)  # SA090 items about this page
    passes: list[str] = field(default_factory=list)

    @property
    def errors(self) -> int:
        return sum(f.severity == "error" for f in self.findings)

    @property
    def warnings(self) -> int:
        return sum(f.severity == "warning" for f in self.findings)


@dataclass
class Ctx:
    checker: LinkChecker
    enabled: set[str]
    no_external: bool
    origin: str
    notes: list[Note] = field(default_factory=list)
    external_skipped: int = 0
    scheme_skipped: int = 0
    unverified: dict[str, tuple[str, list[str]]] = field(default_factory=dict)
    contrast_unread: dict[str, int] = field(default_factory=dict)  # page -> elements not checked
    hidden_controls: dict[str, int] = field(default_factory=dict)  # page -> hidden fields skipped
    _favicon: bool | None = None

    def on(self, *ids: str) -> bool:
        return any(i in self.enabled for i in ids)

    def site_favicon(self) -> bool:
        if self._favicon is None:
            self._favicon = self.checker.check(self.origin + "/favicon.ico").kind == "ok"
        return self._favicon


def add(sev_id: str, message: str, fix: str) -> Finding:
    return Finding(sev_id, CHECKS[sev_id][0], message, fix)


def human(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    return f"{size // 1024} KB" if size >= 1024 else f"{size} B"


def display(url: str) -> str:
    if url.startswith(_crawl.DIR_ORIGIN):
        return url[len(_crawl.DIR_ORIGIN) :] or "/"
    return url


def _run(
    report: PageReport, check_id: str, findings: list[Finding], ok_text: str, ran: bool = True
) -> None:
    if not ran:
        return
    report.findings.extend(findings)
    if not findings:
        report.passes.append(f"{check_id} {ok_text}")


# --- links ----------------------------------------------------------------------------------


def _link_id(kind: str, target: str, internal: bool) -> str:
    if not internal:
        return "SA004"
    if kind == "img":
        return "SA002"
    ext = os.path.splitext(urllib.parse.urlsplit(target).path)[1].lower()
    return "SA003" if ext in _crawl.FILE_EXTS else "SA001"


_LINK_FIX = {
    "SA001": "Fix the href so it points at an existing page, or remove the link.",
    "SA002": "Fix the image src, or add the missing image file at that path.",
    "SA003": "Add the file at that path, or update the link to where it now lives.",
    "SA004": "Update or remove the link. If it opens fine in a browser, the site may block "
    "automated requests.",
}


def check_links(page: CrawledPage, ctx: Ctx, report: PageReport) -> None:
    ids = [i for i in ("SA001", "SA002", "SA003", "SA004") if ctx.on(i)]
    if not ids:
        return
    findings: dict[str, list[Finding]] = {i: [] for i in ids}
    checked = dict.fromkeys(ids, 0)
    seen: set[tuple[str, str]] = set()
    for ref in page.parsed.refs:
        if ref.kind == "asset":
            continue
        target = _crawl.resolve(page.base, ref.raw)
        if target is None:
            if ref.raw.strip() and not ref.raw.strip().startswith("#"):
                ctx.scheme_skipped += 1
            continue
        if (ref.kind, target) in seen:
            continue
        seen.add((ref.kind, target))
        internal = ctx.checker.is_internal(target)
        check_id = _link_id(ref.kind, target, internal)
        if check_id not in findings:
            continue
        if ref.kind == "a" and _crawl.is_unsafe(target):
            if not internal:
                report.info.append(f"not followed (logout/delete-style link): {target}")
            continue
        if not internal and ctx.no_external:
            ctx.external_skipped += 1
            continue
        checked[check_id] += 1
        verdict = ctx.checker.check(target)
        where = f"line {ref.line}: {display(target)}"
        if verdict.kind == "broken":
            findings[check_id].append(
                add(check_id, f"{where} is broken ({verdict.detail})", _LINK_FIX[check_id])
            )
        elif verdict.kind == "blocked":
            _, pages = ctx.unverified.setdefault(target, (verdict.detail, []))
            if report.url not in pages:
                pages.append(report.url)
        elif verdict.kind == "robots":
            report.info.append(f"not checked (disallowed by robots.txt): {target}")
    names = {
        "SA001": "internal link(s)",
        "SA002": "internal image(s)",
        "SA003": "linked file(s)",
        "SA004": "external link(s) and image(s)",
    }
    for check_id in ids:
        if check_id == "SA004" and ctx.no_external:
            continue
        n = checked[check_id]
        ok = f"all {n} {names[check_id]} resolve" if n else f"no {names[check_id]} found"
        _run(report, check_id, findings[check_id], ok)


# --- accessibility --------------------------------------------------------------------------


def check_accessibility(page: CrawledPage, ctx: Ctx, report: PageReport) -> None:
    p = page.parsed
    if ctx.on("SA010"):
        bad = [i for i in p.imgs if i.alt is None and i.role not in ("presentation", "none")]
        _run(
            report,
            "SA010",
            [
                add(
                    "SA010",
                    f'line {i.line}: <img src="{i.src}"> has no alt attribute',
                    'Add alt="a short description", or alt="" if the image is purely decorative.',
                )
                for i in bad
            ],
            f"all {len(p.imgs)} image(s) have alt" if p.imgs else "no images",
        )
    if ctx.on("SA011"):
        missing = not p.lang
        _run(
            report,
            "SA011",
            [
                add(
                    "SA011",
                    "the <html> element has no lang attribute"
                    if p.has_html
                    else "no <html> element found",
                    'Write <html lang="en"> (use the language of the page).',
                )
            ]
            if missing
            else [],
            f'html lang="{p.lang}"',
        )
    if ctx.on("SA012"):
        visible = [c for c in p.controls if not c.hidden]
        if len(visible) < len(p.controls):
            ctx.hidden_controls[report.url] = len(p.controls) - len(visible)
        bad_controls = [c for c in visible if not c.labelled and not (c.id and c.id in p.label_for)]
        _run(
            report,
            "SA012",
            [
                add(
                    "SA012",
                    f"line {c.line}: <{c.tag}{' type=' + c.type if c.tag == 'input' else ''}"
                    f"{' id=' + c.id if c.id else ''}> has no label",
                    'Add <label for="ID">Name</label> and give the field that id, wrap it in a '
                    "<label>, or add aria-label.",
                )
                for c in bad_controls
            ],
            f"all {len(visible)} form field(s) are labelled" if visible else "no form fields",
        )
    if ctx.on("SA013"):
        skips = []
        prev = 0
        for level, text, line in p.headings:
            if prev and level > prev + 1:
                skips.append(
                    add(
                        "SA013",
                        f'line {line}: h{prev} is followed by h{level} ("{text[:40]}")',
                        f"Use h{prev + 1} here, or restyle the heading with CSS instead.",
                    )
                )
            prev = level
        _run(report, "SA013", skips, "heading levels do not skip")
    if ctx.on("SA014"):
        has_h1 = any(level == 1 for level, _, _ in p.headings)
        _run(
            report,
            "SA014",
            [] if has_h1 else [add("SA014", "the page has no h1", "Add one <h1> naming the page.")],
            "has an h1",
        )
    if ctx.on("SA015"):
        vague = []
        for a in p.anchors:
            text = re.sub(r"[^\w\s]", "", a.text.lower()).strip()
            text = " ".join(text.split())
            if not text:
                vague.append(
                    add(
                        "SA015",
                        f"line {a.line}: link to {a.href} has no text",
                        "Put descriptive text inside the link, or add aria-label.",
                    )
                )
            elif text in VAGUE:
                vague.append(
                    add(
                        "SA015",
                        f'line {a.line}: link text "{a.text}" does not say where it goes '
                        f"({a.href})",
                        "Rewrite the text to describe the destination, e.g. "
                        '"Read the pricing guide".',
                    )
                )
        ok = f"all {len(p.anchors)} link(s) have descriptive text" if p.anchors else "no links"
        _run(report, "SA015", vague, ok)
    if ctx.on("SA016"):
        check_contrast(page, ctx, report)


def check_contrast(page: CrawledPage, ctx: Ctx, report: PageReport) -> None:
    pairs = [(c.where, c.fg, c.bg, c.line) for c in page.parsed.color_pairs]
    partial = page.parsed.partial_colors
    for css, line in page.parsed.style_blocks:
        for selector, body in _contrast.css_rules(css):
            decls = _parse.css_decls(body)
            fg, bg = decls.get("color"), _parse.background_value(decls)
            if fg and bg:
                pairs.append((f"rule {selector}", fg, bg, line))
            elif fg or bg:
                partial += 1
    findings = []
    unresolved = 0
    for where, fg_text, bg_text, line in pairs:
        fg, bg = _contrast.parse_color(fg_text), _contrast.parse_color(bg_text)
        if fg is None or bg is None:
            unresolved += 1
            continue
        ratio = _contrast.contrast_ratio(fg, bg)
        if ratio < MIN_CONTRAST:
            findings.append(
                add(
                    "SA016",
                    f"line {line}: {where} has color {fg_text} on {bg_text}, "
                    f"contrast {ratio:.2f}:1 (needs {MIN_CONTRAST}:1)",
                    "Darken the text or lighten the background until the ratio is at least "
                    f"{MIN_CONTRAST}:1 (3:1 is enough for large text).",
                )
            )
    readable = len(pairs) - unresolved
    unread = partial + unresolved
    if findings or readable or not unread:
        ok = f"{readable} color pair(s) have enough contrast" if readable else "no colors set"
        _run(report, "SA016", findings, ok)
    # else: nothing could be read, so this is "not checked" (SA090), never a pass
    if unread:
        ctx.contrast_unread[report.url] = unread


# --- metadata -------------------------------------------------------------------------------


def check_metadata(page: CrawledPage, ctx: Ctx, report: PageReport) -> None:
    p = page.parsed
    if ctx.on("SA020"):
        title = p.titles[0] if p.titles else ""
        _run(
            report,
            "SA020",
            []
            if title
            else [
                add(
                    "SA020",
                    "the page has no <title>" if not p.titles else "the <title> is empty",
                    "Add <title>Page name | Site name</title> inside <head>.",
                )
            ],
            f'title "{title[:50]}"',
        )
    simple = [
        ("SA022", not p.description, "no <meta name=\"description\">",
         'Add <meta name="description" content="One or two sentences about the page.">',
         "has a meta description"),
        ("SA024", not p.canonical, "no <link rel=\"canonical\">",
         'Add <link rel="canonical" href="https://example.com/this-page"> in <head>.',
         "has a canonical link"),
        ("SA026", not p.viewport, "no viewport meta",
         'Add <meta name="viewport" content="width=device-width, initial-scale=1">.',
         "has a viewport meta"),
    ]  # fmt: skip
    for check_id, missing, message, fix, ok in simple:
        if ctx.on(check_id):
            _run(report, check_id, [add(check_id, message, fix)] if missing else [], ok)
    if ctx.on("SA023"):
        gaps = [n for n, v in (("og:title", p.og_title), ("og:image", p.og_image)) if not v]
        _run(
            report,
            "SA023",
            [
                add(
                    "SA023",
                    "missing " + " and ".join(gaps),
                    'Add <meta property="og:title" content="..."> and '
                    '<meta property="og:image" content="https://.../preview.png">.',
                )
            ]
            if gaps
            else [],
            "has og:title and og:image",
        )
    if ctx.on("SA025"):
        missing = not p.has_icon and not ctx.site_favicon()
        _run(
            report,
            "SA025",
            [
                add(
                    "SA025",
                    'no <link rel="icon"> and no /favicon.ico',
                    'Add <link rel="icon" href="/favicon.ico"> and the file.',
                )
            ]
            if missing
            else [],
            "has a favicon",
        )


def check_titles_across_pages(reports: list[tuple[CrawledPage, PageReport]]) -> list[Finding]:
    groups: dict[str, list[str]] = {}
    for page, _ in reports:
        title = page.parsed.titles[0] if page.parsed.titles else ""
        if title:
            groups.setdefault(title.lower(), []).append(display(page.url))
    return [
        add(
            "SA021",
            f'{len(urls)} pages share the title "{key[:50]}": ' + ", ".join(urls[:6]),
            "Give each page its own <title>; it is what search results and browser tabs show.",
        )
        for key, urls in groups.items()
        if len(urls) > 1
    ]


# --- weight ---------------------------------------------------------------------------------


def check_weight(page: CrawledPage, ctx: Ctx, report: PageReport) -> None:
    if not ctx.on("SA030", "SA031"):
        return
    total = page.fetched.size or len(page.fetched.body)
    seen: set[str] = set()
    big_images: list[Finding] = []
    counted = 0
    for ref in page.parsed.refs:
        if ref.kind == "a":
            continue
        target = _crawl.resolve(page.base, ref.raw)
        if target is None or target in seen or not ctx.checker.is_internal(target):
            continue
        seen.add(target)
        size = ctx.checker.size_of(target)
        if size is None:
            continue
        counted += 1
        total += size
        if ref.kind == "img" and size > IMAGE_LIMIT and ctx.on("SA031"):
            big_images.append(
                add(
                    "SA031",
                    f"line {ref.line}: {display(target)} is {human(size)}",
                    "Resize it to its display size and compress it (WebP or AVIF, or a "
                    "tool such as squoosh) to get it under 500 KB.",
                )
            )
    if ctx.on("SA030"):
        over = [
            add(
                "SA030",
                f"the page weighs {human(total)} (HTML plus {counted} same-site resource(s))",
                "Compress or lazy-load the largest images and drop unused scripts and CSS "
                "to get under 2 MB.",
            )
        ]
        _run(report, "SA030", over if total > PAGE_LIMIT else [], f"page weight {human(total)}")
    if ctx.on("SA031"):
        _run(report, "SA031", big_images, "no image over 500 KB")


def check_page(page: CrawledPage, ctx: Ctx) -> PageReport:
    report = PageReport(display(page.url))
    check_links(page, ctx, report)
    check_accessibility(page, ctx, report)
    check_metadata(page, ctx, report)
    check_weight(page, ctx, report)
    return report
