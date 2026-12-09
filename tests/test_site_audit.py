"""Tests for skills/site-audit/scripts/audit.py.

Fixture sites are plain HTML written to tmp_path: one clean site and one broken fixture per
check. Crawl tests serve them from a local http.server on 127.0.0.1; "external" links point at
a second local server on another port. Nothing here touches the real network or the real
runs.log (every call passes --no-log or a temporary --log-file).
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import re
import socket
import sys
import threading
import time
from collections.abc import Iterator
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL = REPO_ROOT / "skills" / "site-audit"
sys.path.insert(0, str(SKILL / "scripts"))

import _contrast  # noqa: E402
import _crawl  # noqa: E402
import _parse  # noqa: E402
import audit  # noqa: E402
from _checks import CHECKS  # noqa: E402

REAL_LOG = SKILL / "runs.log"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100


@pytest.fixture(autouse=True)
def _never_write_the_real_run_log(monkeypatch: pytest.MonkeyPatch) -> None:
    real = audit.append_run_log

    def guarded(path: Path, report: audit.Report) -> None:
        assert path.resolve() != REAL_LOG.resolve(), "a test wrote to the real runs.log"
        real(path, report)

    monkeypatch.setattr(audit, "append_run_log", guarded)


# --- local servers --------------------------------------------------------------------------


@contextlib.contextmanager
def serve(root: Path, redirect_root_to: str | None = None) -> Iterator[SimpleNamespace]:
    hits: list[tuple[str, str, str]] = []

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            pass

        def _reply(self, code: int, body: bytes = b"", location: str = "") -> None:
            self.send_response(code)
            if location:
                self.send_header("Location", location)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command == "GET":
                self.wfile.write(body)

        def _dispatch(self, method: str) -> None:
            hits.append((method, self.path, self.headers.get("User-Agent", "")))
            path = self.path.split("?")[0]
            status = re.fullmatch(r"/status/(\d+)", path)
            redir = re.fullmatch(r"/redir/(\d+)", path)
            if path == "/" and redirect_root_to:
                self._reply(302, location=redirect_root_to)
            elif status:
                self._reply(int(status.group(1)))
            elif path == "/ok":
                self._reply(200, b"ok")
            elif path == "/head405":
                self._reply(405 if method == "HEAD" else 200, b"ok")
            elif path == "/head403":
                self._reply(403 if method == "HEAD" else 200, b"ok")
            elif redir:
                n = int(redir.group(1))
                self._reply(302, location=f"/redir/{n - 1}") if n else self._reply(200, b"ok")
            elif path == "/slow":
                time.sleep(0.8)
                self._reply(200, b"ok")
            elif method == "GET":
                super().do_GET()
            else:
                super().do_HEAD()

        def do_GET(self) -> None:
            self._dispatch("GET")

        def do_HEAD(self) -> None:
            self._dispatch("HEAD")

        def do_POST(self) -> None:
            hits.append(("POST", self.path, self.headers.get("User-Agent", "")))
            self._reply(405)

    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(root)))
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    try:
        yield SimpleNamespace(url=f"http://127.0.0.1:{server.server_address[1]}", hits=hits)
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def ext(tmp_path: Path) -> Iterator[SimpleNamespace]:
    empty = tmp_path / "ext-empty"
    empty.mkdir()
    with serve(empty) as server:
        yield server


# --- fixture sites --------------------------------------------------------------------------


def page(
    body: str,
    *,
    title: str | None = "Home",
    lang: str | None = "en",
    description: bool = True,
    og: bool = True,
    canonical: bool = True,
    icon: bool = True,
    viewport: bool = True,
    head: str = "",
) -> str:
    lang_attr = f' lang="{lang}"' if lang else ""
    parts = ["<!DOCTYPE html>", f"<html{lang_attr}>", '<head><meta charset="utf-8">']
    if title is not None:
        parts.append(f"<title>{title}</title>")
    if description:
        parts.append('<meta name="description" content="A page.">')
    if og:
        parts.append('<meta property="og:title" content="T">')
        parts.append('<meta property="og:image" content="https://example.test/og.png">')
    if canonical:
        parts.append('<link rel="canonical" href="https://example.test/">')
    if icon:
        parts.append('<link rel="icon" href="/favicon.ico">')
    if viewport:
        parts.append('<meta name="viewport" content="width=device-width, initial-scale=1">')
    parts += [head, "</head>", f"<body>{body}</body></html>"]
    return "\n".join(parts)


def index_body(ext_url: str, h1: str = "<h1>Home</h1>", extra: str = "") -> str:
    return f"""{h1}
<nav><a href="/about.html">About us</a> <a href="/docs/guide.pdf">Download the guide</a>
<a href="mailto:hi@example.test">Email us</a> <a href="{ext_url}/ok">External docs</a></nav>
<img src="/assets/logo.png" alt="Logo"><img src="/assets/deco.png" alt="">
<form method="post" action="/submit"><label for="q">Search</label><input id="q" type="text">
<label>Name <input type="text"></label><select aria-label="Sort"><option>a</option></select>
<input type="hidden" name="t"><input type="submit" value="Go"></form>
<p style="color:#000000;background:#ffffff">Readable</p>
{extra}"""


def make_site(
    root: Path,
    ext_url: str,
    *,
    index_extra: str = "",
    h1: str = "<h1>Home</h1>",
    about_title: str = "About",
    files: dict[str, bytes | str] | None = None,
    favicon_file: bool = True,
    **opts: object,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    pages: dict[str, bytes | str] = {
        "index.html": page(index_body(ext_url, h1, index_extra), **opts),  # type: ignore[arg-type]
        "about.html": page(
            '<h1>About</h1><h2>Team</h2><a href="/">Home page</a>', title=about_title
        ),
        "assets/logo.png": PNG,
        "assets/deco.png": PNG,
        "docs/guide.pdf": b"%PDF-1.4 fake",
    }
    if favicon_file:
        pages["favicon.ico"] = b"\x00\x00\x01\x00"
    pages.update(files or {})
    for rel, content in pages.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
    return root


def run(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, dict]:
    code = audit.main([*args, "--json", "--no-log", "--delay", "0"])
    return code, json.loads(capsys.readouterr().out)


def flagged(data: dict) -> dict[str, str]:
    """check id -> severity for every error and warning, site-wide and per page."""
    found = {f["id"]: f["severity"] for f in data["site"]}
    for p in data["pages"]:
        for f in p["errors"] + p["warnings"]:
            found[f["id"]] = f["severity"]
    return found


def by_url(data: dict, url: str) -> dict:
    return next(p for p in data["pages"] if p["url"] == url)


# --- the clean site and one broken fixture per check ------------------------------------------


def test_clean_site_passes_every_check(tmp_path, ext, capsys):
    root = make_site(tmp_path / "site", ext.url)
    code, data = run(capsys, "--dir", str(root))
    assert code == 0, data
    assert data["verdict"] == "PASS" and data["errors"] == 0 and data["warnings"] == 0
    assert {p["url"] for p in data["pages"]} == {"/", "/about.html"}
    passed = {text.split()[0] for text in by_url(data, "/")["passes"]}
    assert passed == set(CHECKS) - {"SA021"}


CASES = {
    "SA001": ("error", {"index_extra": '<a href="/missing.html">The missing page</a>'}),
    "SA002": ("error", {"index_extra": '<img src="/assets/missing.png" alt="gone">'}),
    "SA003": ("error", {"index_extra": '<a href="/docs/old.pdf">The old guide</a>'}),
    "SA010": ("error", {"index_extra": '<img src="/assets/logo.png">'}),
    "SA011": ("error", {"lang": None}),
    "SA012": ("error", {"index_extra": '<input type="text" id="orphan">'}),
    "SA013": ("warning", {"index_extra": "<h3>Skipped a level</h3>"}),
    "SA014": ("warning", {"h1": "<h2>No h1 here</h2>"}),
    "SA015": ("warning", {"index_extra": '<a href="/about.html">click here</a>'}),
    "SA016": (
        "warning",
        {"index_extra": '<p style="color:#aaaaaa;background:#ffffff">Faint</p>'},
    ),
    "SA020": ("error", {"title": None}),
    "SA022": ("warning", {"description": False}),
    "SA023": ("warning", {"og": False}),
    "SA024": ("warning", {"canonical": False}),
    "SA025": ("warning", {"icon": False, "favicon_file": False}),
    "SA026": ("warning", {"viewport": False}),
}


@pytest.mark.parametrize("check_id", sorted(CASES))
def test_each_check_flags_its_fixture_and_nothing_else(check_id, tmp_path, ext, capsys):
    severity, opts = CASES[check_id]
    root = make_site(tmp_path / "site", ext.url, **opts)
    code, data = run(capsys, "--dir", str(root))
    assert flagged(data) == {check_id: severity}
    assert code == (1 if severity == "error" else 0)
    home = by_url(data, "/")
    assert any(f["fix"] for f in home["errors"] + home["warnings"])  # every finding says how to fix


def test_duplicate_titles_are_a_warning_and_do_not_fail_the_audit(tmp_path, ext, capsys):
    root = make_site(tmp_path / "site", ext.url, about_title="Home")
    code, data = run(capsys, "--dir", str(root))
    assert flagged(data) == {"SA021": "warning"}
    assert code == 0 and data["verdict"] == "PASS"
    assert "/about.html" in data["site"][0]["message"]


def test_page_weight_over_2mb_flags_the_page_and_the_image(tmp_path, ext, capsys):
    big = {"assets/big.png": PNG + b"0" * (2_200_000)}
    root = make_site(
        tmp_path / "site",
        ext.url,
        index_extra='<img src="/assets/big.png" alt="big">',
        files=big,
    )
    code, data = run(capsys, "--dir", str(root))
    assert flagged(data) == {"SA030": "warning", "SA031": "warning"}
    assert code == 0


def test_image_between_500kb_and_2mb_flags_only_the_image(tmp_path, ext, capsys):
    root = make_site(
        tmp_path / "site",
        ext.url,
        index_extra='<img src="/assets/mid.png" alt="mid">',
        files={"assets/mid.png": PNG + b"0" * 600_000},
    )
    _, data = run(capsys, "--dir", str(root))
    assert flagged(data) == {"SA031": "warning"}


def test_alt_empty_and_presentation_role_are_not_flagged(tmp_path, ext, capsys):
    extra = '<img src="/assets/deco.png" alt=""><img src="/assets/deco.png" role="presentation">'
    root = make_site(tmp_path / "site", ext.url, index_extra=extra)
    _, data = run(capsys, "--dir", str(root))
    assert "SA010" not in flagged(data)


def test_css_rule_with_low_contrast_is_flagged_and_unreadable_colors_are_reported(
    tmp_path, ext, capsys
):
    style = "<style>.faint { color: #777777; background-color: #888888 }\n"
    style += ".themed { color: var(--fg); background: var(--bg) }\n.half { color: red }</style>"
    root = make_site(tmp_path / "site", ext.url, index_extra=style)
    _, data = run(capsys, "--dir", str(root))
    assert flagged(data) == {"SA016": "warning"}
    home = by_url(data, "/")
    assert ".faint" in home["warnings"][0]["message"]
    assert any(
        "SA016 not checked for 2 element(s)/rule(s) on 1 page(s)" in t for t in data["skipped"]
    )


# --- dir mode specifics ----------------------------------------------------------------------


def test_dir_mode_is_read_only(tmp_path, ext, capsys):
    root = make_site(tmp_path / "site", ext.url, index_extra='<a href="/missing.html">Gone</a>')

    def snapshot() -> dict[str, tuple[str, int]]:
        return {
            str(p.relative_to(root)): (
                hashlib.sha256(p.read_bytes()).hexdigest(),
                p.stat().st_mtime_ns,
            )
            for p in sorted(root.rglob("*"))
            if p.is_file()
        }

    before = snapshot()
    run(capsys, "--dir", str(root))
    assert snapshot() == before


def test_dir_mode_matches_file_names_case_sensitively(tmp_path, ext, capsys):
    root = make_site(
        tmp_path / "site", ext.url, index_extra='<img src="/Assets/logo.png" alt="wrong case">'
    )
    _, data = run(capsys, "--dir", str(root))
    assert flagged(data).get("SA002") == "error"  # a case-sensitive host would 404 this too


def test_dir_mode_resolves_pretty_urls_and_directory_indexes(tmp_path, ext, capsys):
    extra = '<a href="/about">About page</a> <a href="/docs/">Docs index</a>'
    root = make_site(
        tmp_path / "site",
        ext.url,
        index_extra=extra,
        files={"docs/index.html": page("<h1>Docs</h1>", title="Docs")},
    )
    code, data = run(capsys, "--dir", str(root))
    assert code == 0 and flagged(data) == {}
    assert {p["url"] for p in data["pages"]} == {"/", "/about.html", "/docs/"}


def test_dir_without_index_is_sa000(tmp_path, capsys):
    root = tmp_path / "empty"
    root.mkdir()
    code, data = run(capsys, "--dir", str(root))
    assert code == 1 and data["site"][0]["id"] == "SA000"
    assert "no index.html" in data["site"][0]["message"]


# --- external links ---------------------------------------------------------------------------


def external_site(tmp_path: Path, links: list[str]) -> Path:
    anchors = " ".join(f'<a href="{u}">Link number {i}</a>' for i, u in enumerate(links))
    return make_site(tmp_path / "site", "http://127.0.0.1:9", index_extra=anchors).parent / "site"


def ext_warnings(data: dict) -> list[str]:
    return [f["message"] for f in by_url(data, "/")["warnings"] if f["id"] == "SA004"]


@pytest.mark.parametrize("path", ["/status/404", "/status/410", "/status/500", "/status/503"])
def test_dead_external_links_are_sa004_warnings(path, tmp_path, ext, capsys):
    root = make_site(
        tmp_path / "site", ext.url, index_extra=f'<a href="{ext.url}{path}">Dead link</a>'
    )
    code, data = run(capsys, "--dir", str(root))
    assert code == 0
    assert len(ext_warnings(data)) == 1 and path in ext_warnings(data)[0]


def test_external_timeout_and_dns_failure_are_sa004_warnings(tmp_path, ext, capsys, monkeypatch):
    real = socket.getaddrinfo

    def fake(host, *args, **kwargs):
        if host == "dns-fail.test":
            raise socket.gaierror(-2, "Name or service not known")
        return real(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", fake)
    extra = f'<a href="{ext.url}/slow">Slow</a> <a href="http://dns-fail.test/x">Nowhere</a>'
    root = make_site(tmp_path / "site", ext.url, index_extra=extra)
    code, data = run(capsys, "--dir", str(root), "--timeout", "0.2")
    messages = ext_warnings(data)
    assert code == 0 and len(messages) == 2
    assert any("timed out" in m for m in messages)
    assert any("DNS lookup failed" in m for m in messages)


@pytest.mark.parametrize("status", [999, 403, 429])
def test_sites_that_block_crawlers_are_unverified_not_warnings(status, tmp_path, ext, capsys):
    url = f"{ext.url}/status/{status}"
    root = make_site(tmp_path / "site", ext.url, index_extra=f'<a href="{url}">Profile page</a>')
    code, data = run(capsys, "--dir", str(root))
    assert code == 0 and flagged(data) == {}
    assert [
        t for t in data["skipped"] if url in t and "unverified (site blocks automated checks)" in t
    ]
    assert not any(url in w for w in ext_warnings(data))
    assert data["info"] >= 1
    methods = [m for m, p, _ in ext.hits if p == f"/status/{status}"]
    assert methods == (["HEAD", "GET"] if status == 403 else ["HEAD"])  # 429/999: no second try


def test_head_refused_falls_back_to_get(tmp_path, ext, capsys):
    extra = f'<a href="{ext.url}/head405">One</a> <a href="{ext.url}/head403">Two</a>'
    root = make_site(tmp_path / "site", ext.url, index_extra=extra)
    code, data = run(capsys, "--dir", str(root))
    assert code == 0 and flagged(data) == {} and by_url(data, "/")["info"] == []


def test_redirect_chains_are_followed_up_to_five_hops(tmp_path, ext, capsys):
    extra = (
        f'<a href="{ext.url}/redir/3">Short chain</a> <a href="{ext.url}/redir/7">Long chain</a>'
    )
    root = make_site(tmp_path / "site", ext.url, index_extra=extra)
    _, data = run(capsys, "--dir", str(root))
    messages = ext_warnings(data)
    assert len(messages) == 1 and "/redir/7" in messages[0] and "redirect chain" in messages[0]


def test_no_external_makes_no_requests_and_says_so(tmp_path, ext, capsys):
    root = make_site(
        tmp_path / "site", ext.url, index_extra=f'<a href="{ext.url}/status/404">Dead link</a>'
    )
    code, data = run(capsys, "--dir", str(root), "--no-external")
    assert code == 0 and flagged(data) == {}
    assert ext.hits == []
    assert any("SA004 skipped (--no-external)" in note for note in data["skipped"])
    assert not any(t.startswith("SA004") for t in by_url(data, "/")["passes"])


# --- crawling a served site -------------------------------------------------------------------


def test_url_mode_crawls_same_site_politely_and_read_only(tmp_path, ext, capsys):
    root = make_site(tmp_path / "site", ext.url)
    with serve(root) as site:
        code, data = run(capsys, "--url", site.url)
    assert code == 0, data
    assert {p["url"] for p in data["pages"]} == {f"{site.url}/", f"{site.url}/about.html"}
    assert {method for method, _, _ in site.hits} <= {"GET", "HEAD"}
    assert not any(path == "/submit" for _, path, _ in site.hits)  # the form is never submitted
    assert all("site-audit" in ua and "read-only" in ua for _, _, ua in site.hits)
    assert {method for method, _, _ in ext.hits} == {"HEAD"}  # external pages are not crawled


def test_max_pages_caps_the_crawl_and_reports_it(tmp_path, ext, capsys):
    links = " ".join(f'<a href="/p{i}.html">Page number {i}</a>' for i in range(5))
    pages = {f"p{i}.html": page(f"<h1>P{i}</h1>", title=f"P{i}") for i in range(5)}
    root = make_site(tmp_path / "site", ext.url, index_extra=links, files=pages)
    with serve(root) as site:
        _, data = run(capsys, "--url", site.url, "--max-pages", "3", "--no-external")
    assert len(data["pages"]) == 3
    assert any("page cap reached" in note for note in data["skipped"])


def test_robots_txt_disallowed_paths_are_never_requested(tmp_path, ext, capsys):
    extra = '<a href="/private/secret.html">Secret page</a> <img src="/private/x.png" alt="x">'
    root = make_site(
        tmp_path / "site",
        ext.url,
        index_extra=extra,
        files={
            "robots.txt": "User-agent: *\nDisallow: /private/\n",
            "private/secret.html": page("<h1>Secret</h1>", title="Secret"),
            "private/x.png": PNG,
        },
    )
    with serve(root) as site:
        code, data = run(capsys, "--url", site.url, "--no-external")
    assert code == 0, data
    assert not any(path.startswith("/private/") for _, path, _ in site.hits)
    assert not any("/private/" in p["url"] for p in data["pages"])
    assert any("disallowed by robots.txt" in t for t in by_url(data, f"{site.url}/")["info"])


def test_robots_txt_disallowing_everything_stops_the_audit(tmp_path, ext, capsys):
    root = make_site(
        tmp_path / "site", ext.url, files={"robots.txt": "User-agent: *\nDisallow: /\n"}
    )
    with serve(root) as site:
        code, data = run(capsys, "--url", site.url)
    assert code == 1 and data["site"][0]["id"] == "SA000"
    assert [path for _, path, _ in site.hits] == ["/robots.txt"]


def test_robots_crawl_delay_is_read():
    parser = _crawl.RobotFileParser()
    parser.parse(["User-agent: *", "Crawl-delay: 2"])
    robots = _crawl.Robots(parser, disallow_all=False, note="")
    assert robots.crawl_delay() == 2.0


def test_logout_and_delete_links_are_never_followed(tmp_path, ext, capsys):
    extra = (
        '<a href="/logout">Log out of the account</a> <a href="/account/delete">Delete account</a>'
        '<a href="/settings?action=unsubscribe">Unsubscribe from mail</a>'
        f'<a href="{ext.url}/sign-out">Sign out elsewhere</a>'
    )
    root = make_site(tmp_path / "site", ext.url, index_extra=extra)
    with serve(root) as site:
        code, data = run(capsys, "--url", site.url)
    assert code == 0, data
    requested = [path for _, path, _ in site.hits + ext.hits]
    assert not any(re.search(r"logout|delete|unsubscribe|sign-out", p) for p in requested)
    notes = " ".join(data["skipped"] + by_url(data, f"{site.url}/")["info"])
    assert "not followed" in notes and "/logout" in notes and "sign-out" in notes


def test_start_url_redirecting_to_another_host_is_followed_and_reported(tmp_path, ext, capsys):
    target = make_site(tmp_path / "target", ext.url)
    with (
        serve(target) as dest,
        serve(tmp_path / "ext-empty", redirect_root_to=dest.url + "/") as src,
    ):
        code, data = run(capsys, "--url", src.url, "--no-external")
    assert code == 0, data
    assert {p["url"] for p in data["pages"]} == {f"{dest.url}/", f"{dest.url}/about.html"}
    assert any("redirected to" in note for note in data["skipped"])


def test_unreachable_start_url_is_sa000(capsys):
    code, data = run(capsys, "--url", "http://127.0.0.1:9/", "--timeout", "0.5")
    assert code == 1 and data["site"][0]["id"] == "SA000"


# --- CLI: usage, selection, output, log -------------------------------------------------------


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["--url", "http://127.0.0.1:1", "--dir", "."],
        ["--url", "ftp://example.test/"],
        ["--url", "example.test"],
        ["--dir", "/definitely/not/here"],
        ["--dir", ".", "--only", "SA999"],
        ["--dir", ".", "--skip", "nope"],
        ["--dir", ".", "--max-pages", "0"],
    ],
)
def test_bad_usage_exits_2(args, capsys):
    with pytest.raises(SystemExit) as excinfo:
        audit.main([*args, "--no-log"])
    assert excinfo.value.code == 2
    capsys.readouterr()


def test_only_and_skip_select_checks_and_report_the_rest_as_not_run(tmp_path, ext, capsys):
    root = make_site(
        tmp_path / "site",
        ext.url,
        index_extra='<img src="/assets/logo.png"><a href="/gone">Gone page</a>',
    )
    _, only = run(capsys, "--dir", str(root), "--only", "SA010")
    assert flagged(only) == {"SA010": "error"}
    assert by_url(only, "/")["errors"][0]["id"] == "SA010"
    assert any("not run (--only/--skip)" in note and "SA001" in note for note in only["skipped"])
    _, skipped = run(capsys, "--dir", str(root), "--skip", "SA010,SA001")
    assert "SA010" not in flagged(skipped) and "SA001" not in flagged(skipped)


def test_markdown_report_groups_by_page_with_fixes_and_overall_verdict(tmp_path, ext, capsys):
    root = make_site(tmp_path / "site", ext.url, lang=None)
    code = audit.main(["--dir", str(root), "--no-log", "--delay", "0"])
    out = capsys.readouterr().out
    assert code == 1
    assert "**Overall: FAIL**" in out and "## / — FAIL" in out and "## /about.html — PASS" in out
    assert "**Errors**" in out and "**Passes (" in out and "_Fix:_" in out
    assert "Skipped and unverified (SA090)" in out


def test_run_log_gets_one_line_per_run_and_never_the_query_string(tmp_path, ext, capsys):
    root = make_site(tmp_path / "site", ext.url)
    log = tmp_path / "runs.log"
    audit.main(["--dir", str(root), "--delay", "0", "--log-file", str(log)])
    audit.main(["--dir", str(root), "--delay", "0", "--log-file", str(log)])
    capsys.readouterr()
    lines = log.read_text().splitlines()
    assert len(lines) == 2 and "result=PASS" in lines[0] and "pages=2" in lines[0]
    report = audit.Report("https://user:pw@example.test/a?token=1", "url", 50)
    assert audit.log_target(report) == "https://example.test/a"


def test_no_log_writes_nothing(tmp_path, ext, capsys):
    root = make_site(tmp_path / "site", ext.url)
    log = tmp_path / "runs.log"
    audit.main(["--dir", str(root), "--delay", "0", "--no-log", "--log-file", str(log)])
    capsys.readouterr()
    assert not log.exists()


# --- helper modules ---------------------------------------------------------------------------


def test_parser_label_association_and_svg_titles():
    html = (
        '<html lang="en"><head><title>Real</title></head><body><svg><title>Icon</title></svg>'
        '<label for="a">A</label><input id="a"><label>B <input></label>'
        '<input aria-label="C"><input id="orphan"><textarea></textarea></body></html>'
    )
    parsed = _parse.parse_html(html)
    assert parsed.titles == ["Real"]
    unlabelled = [c for c in parsed.controls if not c.labelled and c.id not in parsed.label_for]
    assert [c.tag for c in unlabelled] == ["input", "textarea"]


def test_parser_collects_link_text_including_image_alt():
    parsed = _parse.parse_html(
        '<a href="/x"><img src="a.png" alt="Pricing guide"></a><a href="/y"></a>'
    )
    assert [(a.href, a.text) for a in parsed.anchors] == [("/x", "Pricing guide"), ("/y", "")]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("#fff", (255, 255, 255)),
        ("#000000", (0, 0, 0)),
        ("rgb(255, 0, 0)", (255, 0, 0)),
        ("rgb(100% 0% 0%)", (255, 0, 0)),
        ("white", (255, 255, 255)),
        ("rgba(0,0,0,0.5)", None),
        ("#00000080", None),
        ("var(--x)", None),
        ("hsl(0, 0%, 0%)", None),
    ],
)
def test_color_parsing(text, expected):
    assert _contrast.parse_color(text) == expected


def test_contrast_ratio_matches_wcag():
    assert round(_contrast.contrast_ratio((0, 0, 0), (255, 255, 255)), 1) == 21.0
    assert round(_contrast.contrast_ratio((153, 153, 153), (255, 255, 255)), 2) == 2.85


def test_hidden_honeypot_field_is_not_flagged_but_is_reported(tmp_path, ext, capsys):
    trap = (
        '<input type="checkbox" name="botcheck" class="hidden" tabindex="-1" aria-hidden="true">'
        '<input type="text" name="trap2" style="display: none">'
    )
    root = make_site(tmp_path / "site", ext.url, index_extra=trap)
    code, data = run(capsys, "--dir", str(root))
    assert code == 0 and flagged(data) == {}
    assert any("SA012 not checked for 2 hidden form field(s)" in t for t in data["skipped"])


def test_visible_unlabelled_checkbox_is_still_flagged(tmp_path, ext, capsys):
    root = make_site(tmp_path / "site", ext.url, index_extra='<input type="checkbox" name="agree">')
    _, data = run(capsys, "--dir", str(root))
    assert flagged(data) == {"SA012": "error"}


def test_unverified_link_on_every_page_is_requested_once_and_listed_once(tmp_path, ext, capsys):
    url = f"{ext.url}/status/999"
    link = f'<a href="{url}">Profile page</a>'
    root = make_site(
        tmp_path / "site",
        ext.url,
        index_extra=link,
        files={"about.html": page(f"<h1>About</h1>{link}", title="About")},
    )
    _, data = run(capsys, "--dir", str(root))
    notes = [t for t in data["skipped"] if url in t]
    assert len(notes) == 1 and "linked from 2 page(s)" in notes[0]
    assert [m for m, path, _ in ext.hits if path == "/status/999"] == ["HEAD"]


def test_contrast_is_not_a_pass_when_no_color_pair_could_be_read(tmp_path, ext, capsys):
    unreadable = page('<h1>About</h1><p style="color:red">half a pair</p>', title="About")
    root = make_site(tmp_path / "site", ext.url, files={"about.html": unreadable})
    code, data = run(capsys, "--dir", str(root))
    assert code == 0 and flagged(data) == {}
    assert not any(t.startswith("SA016") for t in by_url(data, "/about.html")["passes"])
    assert any(t.startswith("SA016") for t in by_url(data, "/")["passes"])
    assert any(
        "SA016 not checked for 1 element(s)/rule(s) on 1 page(s)" in t for t in data["skipped"]
    )
