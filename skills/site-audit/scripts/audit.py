#!/usr/bin/env python3
"""Audit a website or a folder of built HTML: links, accessibility, metadata and page weight.

Read-only: it only sends GET and HEAD requests (or reads files), never submits a form and never
follows logout or delete links. Standard library only, Python 3.11+. Exit 0 = PASS (warnings
allowed), 1 = at least one error, 2 = bad usage.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import _checks
import _crawl
from _checks import CHECKS, Finding, PageReport

DEFAULT_LOG = Path(__file__).resolve().parent.parent / "runs.log"


@dataclass
class Report:
    target: str
    mode: str
    max_pages: int
    pages: list[PageReport] = field(default_factory=list)
    site_findings: list[Finding] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # site-wide SA090 items

    @property
    def errors(self) -> int:
        return sum(f.severity == "error" for f in self.site_findings) + sum(
            p.errors for p in self.pages
        )

    @property
    def warnings(self) -> int:
        return sum(f.severity == "warning" for f in self.site_findings) + sum(
            p.warnings for p in self.pages
        )

    @property
    def info(self) -> int:
        return len(self.notes) + sum(len(p.info) for p in self.pages)

    @property
    def verdict(self) -> str:
        return "FAIL" if self.errors else "PASS"


def parse_ids(value: str, parser: argparse.ArgumentParser) -> set[str]:
    ids = {part.strip().upper() for part in value.split(",") if part.strip()}
    unknown = sorted(ids - set(CHECKS))
    if unknown:
        parser.error(f"unknown check id(s): {', '.join(unknown)} (valid: SA001 to SA031)")
    return ids


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Audit a website (--url) or a folder of built HTML (--dir): broken links, "
        "accessibility basics, metadata and page weight. Read-only. Exit 1 on any error.",
    )
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--url", help="start page of a site to crawl (same-site pages only)")
    target.add_argument("--dir", help="folder of built HTML, e.g. a static site's output")
    parser.add_argument("--max-pages", type=int, default=50, help="pages to crawl (default 50)")
    parser.add_argument("--no-external", action="store_true", help="do not check external links")
    parser.add_argument("--only", metavar="IDS", help="run only these checks, e.g. SA001,SA010")
    parser.add_argument("--skip", metavar="IDS", help="skip these checks")
    parser.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    parser.add_argument(
        "--delay", type=float, default=0.5, help="seconds between requests to a host"
    )
    parser.add_argument("--timeout", type=float, default=10.0, help="seconds per request")
    parser.add_argument("--no-log", action="store_true", help="do not append to runs.log")
    parser.add_argument(
        "--log-file", type=Path, help="run log path (default: runs.log in the skill)"
    )
    return parser


def run_audit(
    *,
    url: str | None,
    folder: Path | None,
    max_pages: int,
    no_external: bool,
    enabled: set[str],
    delay: float,
    timeout: float,
) -> Report:
    http = _crawl.HttpSource(delay=delay, timeout=timeout)
    source: _crawl.HttpSource | _crawl.DirSource = http
    robots: _crawl.Robots | None = None
    if folder is not None:
        source = _crawl.DirSource(folder)
        start = _crawl.DIR_ORIGIN + "/"
        report = Report(str(folder), "dir", max_pages)
    else:
        assert url is not None
        start = _crawl.normalize(url)
        report = Report(start, "url", max_pages)
    host = urllib.parse.urlsplit(start).netloc
    origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(start))
    if folder is None:
        robots = _crawl.Robots.load(http, origin)
        wanted = robots.crawl_delay()
        if wanted:
            http.host_delay[host] = min(wanted, _crawl.MAX_CRAWL_DELAY)
    checker = _crawl.LinkChecker(source, {host}, robots, http)
    result = _crawl.crawl(source, start, checker, max_pages)
    notes = [n.text for n in result.notes]
    if result.start_error:
        reason = result.start_error
        if folder is not None and reason == "HTTP 404":
            reason = "no index.html in the folder"
        report.site_findings.append(
            Finding(
                "SA000",
                "error",
                f"the site could not be audited: {reason}",
                "Check the URL or folder (it must contain the built index.html) and run again.",
            )
        )
        report.notes = notes
        return report
    ctx = _checks.Ctx(checker, enabled, no_external, origin)
    crawled = []
    for page in result.pages:
        crawled.append((page, _checks.check_page(page, ctx)))
    report.pages = [r for _, r in crawled]
    if "SA021" in enabled:
        if len(crawled) >= 2:
            report.site_findings.extend(_checks.check_titles_across_pages(crawled))
        else:
            notes.append("SA021 not run: it compares titles and only one page was audited")
    for target, (detail, pages) in ctx.unverified.items():
        where = ", ".join(pages[:3]) + (f" and {len(pages) - 3} more" if len(pages) > 3 else "")
        notes.append(
            f"unverified (site blocks automated checks): {target} ({detail}), "
            f"linked from {len(pages)} page(s): {where}"
        )
    if ctx.contrast_unread:
        notes.append(
            f"SA016 not checked for {sum(ctx.contrast_unread.values())} element(s)/rule(s) on "
            f"{len(ctx.contrast_unread)} page(s): they set only one of color/background or use "
            "a value that cannot be read from the CSS text"
        )
    if ctx.hidden_controls:
        notes.append(
            f"SA012 not checked for {sum(ctx.hidden_controls.values())} hidden form field(s) on "
            f"{len(ctx.hidden_controls)} page(s) (aria-hidden, hidden or display:none, such as "
            "spam-trap fields)"
        )
    if no_external and "SA004" in enabled:
        notes.append(
            f"SA004 skipped (--no-external): {ctx.external_skipped} external link(s) not checked"
        )
    if ctx.scheme_skipped:
        notes.append(
            f"{ctx.scheme_skipped} mailto:, tel:, javascript: or data: link(s) cannot be "
            "checked and were skipped"
        )
    if folder is not None:
        notes.append("robots.txt and the request delay do not apply in --dir mode (no requests)")
    if "SA016" in enabled:
        notes.append(
            "SA016 checks only inline styles and <style> rules; linked stylesheets, inherited "
            "and computed colors need a browser"
        )
    if {"SA030", "SA031"} & enabled:
        notes.append("SA030/SA031 count same-site resources only; external images are not sized")
    off = sorted(set(CHECKS) - enabled)
    if off:
        notes.append("not run (--only/--skip): " + ", ".join(off))
    report.notes = notes
    return report


# --- output ---------------------------------------------------------------------------------


def _finding_lines(findings: list[Finding]) -> list[str]:
    lines = []
    for f in sorted(findings, key=lambda f: f.id):
        lines.append(f"- **{f.id}** {f.message}  ")
        lines.append(f"  _Fix:_ {f.fix}")
    return lines


def render_markdown(report: Report) -> str:
    today = datetime.now(UTC).date().isoformat()
    out = [
        "# site-audit report",
        "",
        f"Target: `{report.target}` · {len(report.pages)} page(s) audited · max "
        f"{report.max_pages} · {today}",
        "",
        f"**Overall: {report.verdict}** · {report.errors} error(s), {report.warnings} "
        f"warning(s), {report.info} info",
    ]
    if report.site_findings:
        out += ["", "## Site-wide", ""]
        for sev, label in (("error", "Errors"), ("warning", "Warnings")):
            items = [f for f in report.site_findings if f.severity == sev]
            if items:
                out += [f"**{label}**", "", *_finding_lines(items), ""]
    for page in report.pages:
        status = "FAIL" if page.errors else "PASS"
        out += [
            "",
            f"## {page.url} — {status}",
            "",
            f"{page.errors} error(s), {page.warnings} warning(s), {len(page.info)} info",
            "",
        ]
        for sev, label in (("error", "Errors"), ("warning", "Warnings")):
            items = [f for f in page.findings if f.severity == sev]
            if items:
                out += [f"**{label}**", "", *_finding_lines(items), ""]
        if page.info:
            out += ["**Info (SA090: skipped or unverified)**", ""]
            out += [f"- {text}" for text in page.info] + [""]
        if page.passes:
            ids = ", ".join(text.split()[0] for text in page.passes)
            out += [f"**Passes ({len(page.passes)}):** {ids}", ""]
    if report.notes:
        out += ["", "## Skipped and unverified (SA090)", ""]
        out += [f"- {text}" for text in report.notes]
    return "\n".join(out).rstrip() + "\n"


def render_json(report: Report) -> str:
    def finding(f: Finding) -> dict[str, str]:
        return {"id": f.id, "severity": f.severity, "message": f.message, "fix": f.fix}

    data = {
        "target": report.target,
        "mode": report.mode,
        "verdict": report.verdict,
        "errors": report.errors,
        "warnings": report.warnings,
        "info": report.info,
        "site": [finding(f) for f in report.site_findings],
        "pages": [
            {
                "url": p.url,
                "errors": [finding(f) for f in p.findings if f.severity == "error"],
                "warnings": [finding(f) for f in p.findings if f.severity == "warning"],
                "info": p.info,
                "passes": p.passes,
            }
            for p in report.pages
        ],
        "skipped": report.notes,
    }
    return json.dumps(data, indent=2)


def log_target(report: Report) -> str:
    if report.mode == "dir":
        return report.target
    parts = urllib.parse.urlsplit(report.target)
    return f"{parts.scheme}://{parts.hostname or ''}{parts.path}"  # no credentials or query


def append_run_log(path: Path, report: Report) -> None:
    line = (
        f"{datetime.now(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')} target={log_target(report)} "
        f"pages={len(report.pages)} errors={report.errors} warnings={report.warnings} "
        f"result={report.verdict}\n"
    )
    try:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line)
    except OSError as exc:
        print(f"site-audit: could not write the run log: {exc}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.max_pages < 1:
        parser.error("--max-pages must be at least 1")
    if args.delay < 0 or args.timeout <= 0:
        parser.error("--delay must be 0 or more and --timeout more than 0")
    enabled = set(CHECKS)
    if args.only:
        enabled &= parse_ids(args.only, parser)
    if args.skip:
        enabled -= parse_ids(args.skip, parser)
    folder: Path | None = None
    if args.dir is not None:
        folder = Path(args.dir)
        if not folder.is_dir():
            parser.error(f"--dir is not a folder: {args.dir}")
    else:
        parts = urllib.parse.urlsplit(args.url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            parser.error("--url must be an http:// or https:// address")
    report = run_audit(
        url=args.url,
        folder=folder,
        max_pages=args.max_pages,
        no_external=args.no_external,
        enabled=enabled,
        delay=args.delay,
        timeout=args.timeout,
    )
    print(render_json(report) if args.json else render_markdown(report), end="")
    if not args.no_log:
        append_run_log(args.log_file or DEFAULT_LOG, report)
    return 1 if report.errors else 0


if __name__ == "__main__":
    sys.exit(main())
