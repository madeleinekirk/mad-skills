"""Fetching, robots.txt, crawling and link verification for site-audit.

Helper module (leading underscore): imported by audit.py. Read-only by construction: the only
HTTP methods used are GET and HEAD, no form is ever submitted, and links that look like
logout or delete actions are never requested.
"""

from __future__ import annotations

import contextlib
import mimetypes
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from urllib.robotparser import RobotFileParser

import _parse

USER_AGENT = (
    "site-audit/0.1 (+https://github.com/madeleinekirk/mad-skills; "
    "read-only link and accessibility audit)"
)
ROBOTS_TOKEN = "site-audit"
MAX_REDIRECTS = 5
PAGE_CAP = 5 * 1024 * 1024  # bytes read per page
SIZE_CAP = 3 * 1024 * 1024  # bytes read when an image has no Content-Length
MAX_CRAWL_DELAY = 10.0
DIR_ORIGIN = "http://site.local"  # pseudo origin so --dir mode shares all URL logic

REDIRECTS = {301, 302, 303, 307, 308}
GET_FALLBACK = {403, 405, 501}  # HEAD refused: try GET once before judging
BLOCKED = {999, 403, 429}  # sites that block automated checks even when the link works

FILE_EXTS = {
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".csv",
    ".txt", ".rtf", ".zip", ".gz", ".tar", ".epub", ".mp3", ".mp4", ".mov", ".wav",
    ".json", ".xml",
}  # fmt: skip
NON_PAGE_EXTS = FILE_EXTS | {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".svg", ".ico", ".css", ".js", ".woff",
    ".woff2", ".ttf",
}  # fmt: skip
UNSAFE = re.compile(
    r"(?:^|[/_.?&=-])(?:log-?out|sign-?out|sign-?off|delete|remove|unsubscribe)(?:$|[/_.?&=-])",
    re.I,
)


@dataclass
class Fetched:
    url: str
    final_url: str
    status: int | None
    content_type: str = ""
    body: bytes = b""
    size: int | None = None
    error: str | None = None
    location: str = ""

    @property
    def ok(self) -> bool:
        return self.status is not None and 200 <= self.status < 300

    @property
    def is_html(self) -> bool:
        return "html" in self.content_type.lower()


@dataclass
class Note:
    """An SA090 item: something skipped or unverified, never silent."""

    text: str
    page: str = ""


def iri_to_uri(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(parts.path, safe="/%:@!$&'()*+,;=~-._")
    query = urllib.parse.quote(parts.query, safe="=&%+:/?@!$'()*,;~-._")
    netloc = parts.netloc
    if not netloc.isascii():
        with contextlib.suppress(UnicodeError):  # else leave it; the request fails and is reported
            netloc = netloc.encode("idna").decode("ascii")
    return urllib.parse.urlunsplit((parts.scheme, netloc, path, query, ""))


def describe_error(exc: BaseException) -> str:
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(reason, socket.gaierror):
        return "DNS lookup failed"
    if isinstance(reason, TimeoutError):
        return "timed out"
    return f"connection failed ({reason})"


# --- sources ----------------------------------------------------------------------------------


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


class HttpSource:
    """GET and HEAD over HTTP with a per-host delay, a clear User-Agent and manual redirects."""

    mode = "url"

    def __init__(self, delay: float = 0.5, timeout: float = 10.0) -> None:
        self.delay = delay
        self.timeout = timeout
        self.host_delay: dict[str, float] = {}
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()
        self._opener = urllib.request.build_opener(_NoRedirect)

    def _wait(self, host: str) -> None:
        with self._lock:
            gap = max(self.delay, self.host_delay.get(host, 0.0))
            wait = self._last.get(host, 0.0) + gap - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last[host] = time.monotonic()

    def _once(self, method: str, url: str, read: bool, cap: int) -> Fetched:
        host = urllib.parse.urlsplit(url).netloc
        self._wait(host)
        try:
            req = urllib.request.Request(
                iri_to_uri(url),
                method=method,
                headers={"User-Agent": USER_AGENT, "Accept": "text/html,*/*;q=0.8"},
            )
        except ValueError as exc:
            return Fetched(url, url, None, error=f"invalid URL ({exc})")
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                return self._result(url, resp.status, resp.headers, resp, method, read, cap)
        except urllib.error.HTTPError as exc:
            try:
                return self._result(url, exc.code, exc.headers, None, method, False, cap)
            finally:
                exc.close()
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return Fetched(url, url, None, error=describe_error(exc))
        except Exception as exc:  # http.client errors and the like: report, never crash
            return Fetched(url, url, None, error=f"request failed ({type(exc).__name__})")

    @staticmethod
    def _result(
        url: str, status: int, headers: object, resp: object, method: str, read: bool, cap: int
    ) -> Fetched:
        get = headers.get  # type: ignore[attr-defined]
        declared = get("Content-Length", "")
        size = int(declared) if declared.isdigit() else None
        body = b""
        if resp is not None and read and method == "GET":
            body = resp.read(cap + 1)  # type: ignore[attr-defined]
            if size is None or len(body) > size:
                size = len(body)
            body = body[:cap]
        return Fetched(
            url, url, status, get("Content-Type", ""), body, size, location=get("Location", "")
        )

    def request(self, method: str, url: str, *, read: bool = False, cap: int = PAGE_CAP) -> Fetched:
        current, hops = url, 0
        while True:
            res = self._once(method, current, read, cap)
            if res.status in REDIRECTS and res.location:
                hops += 1
                if hops > MAX_REDIRECTS:
                    return Fetched(
                        url, current, None, error=f"redirect chain longer than {MAX_REDIRECTS}"
                    )
                current = urllib.parse.urljoin(current, res.location)
                continue
            res.url, res.final_url = url, current
            return res


class DirSource:
    """A folder of built HTML served under a pseudo origin. Matches names case-sensitively."""

    mode = "dir"

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def _exact(self, rel: str) -> Path | None:
        """The file for a URL path, with exact-case names: hosts are case-sensitive even when
        the local filesystem (macOS, Windows) is not."""
        parts = [p for p in urllib.parse.unquote(rel).split("/") if p and p != "."]
        if ".." in parts:
            return None
        current = self.root
        for part in parts:
            if not current.is_dir() or part not in os.listdir(current):
                return None
            current = current / part
        return current

    def locate(self, rel: str) -> Path | None:
        target = self._exact(rel)
        if target is None:
            return None
        if target.is_dir():
            index = target / "index.html"
            return index if index.is_file() else None
        if target.is_file():
            return target
        return None

    def request(self, method: str, url: str, *, read: bool = False, cap: int = PAGE_CAP) -> Fetched:
        path = urllib.parse.urlsplit(url).path or "/"
        target = self.locate(path)
        if target is None and not path.endswith("/") and "." not in path.rsplit("/", 1)[-1]:
            target = self.locate(path + ".html")  # /about -> about.html, as static hosts do
        if target is None:
            return Fetched(url, url, 404)
        ctype = mimetypes.guess_type(target.name)[0] or ""
        body = target.read_bytes()[:cap] if read and method == "GET" else b""
        rel = target.relative_to(self.root).as_posix()
        if target.name == "index.html":  # /docs/index.html and /docs/ are one page
            rel = rel[: -len("index.html")]
        canonical = f"{DIR_ORIGIN}/{rel}"
        return Fetched(url, canonical, 200, ctype, body, target.stat().st_size)


# --- robots.txt -----------------------------------------------------------------------------


class Robots:
    def __init__(self, parser: RobotFileParser | None, *, disallow_all: bool, note: str) -> None:
        self._parser = parser
        self.disallow_all = disallow_all
        self.note = note

    def allowed(self, url: str) -> bool:
        if self.disallow_all:
            return False
        return True if self._parser is None else self._parser.can_fetch(ROBOTS_TOKEN, url)

    def crawl_delay(self) -> float | None:
        if self._parser is None or self.disallow_all:
            return None
        delay = self._parser.crawl_delay(ROBOTS_TOKEN)
        return float(delay) if delay else None

    @classmethod
    def load(cls, source: HttpSource, origin: str) -> Robots:
        res = source.request("GET", origin + "/robots.txt", read=True, cap=512 * 1024)
        if res.ok:
            parser = RobotFileParser()
            parser.parse(res.body.decode("utf-8", "replace").splitlines())
            return cls(parser, disallow_all=False, note="")
        if res.status in (401, 403):
            return cls(None, disallow_all=True, note=f"robots.txt returned {res.status}")
        if res.status is None or res.status >= 500:
            why = res.error or f"HTTP {res.status}"
            return cls(None, disallow_all=True, note=f"robots.txt could not be read ({why})")
        return cls(None, disallow_all=False, note="")  # 404 and other 4xx: no rules


# --- link verification ----------------------------------------------------------------------


@dataclass
class Verdict:
    kind: str  # ok | broken | blocked | robots
    status: int | None = None
    detail: str = ""
    size: int | None = None


class LinkChecker:
    """Resolves URLs once each (cached), internal or external, politely."""

    def __init__(
        self,
        source: HttpSource | DirSource,
        hosts: set[str],
        robots: Robots | None,
        http: HttpSource,
    ) -> None:
        self.source = source
        self.http = http  # external links always go over HTTP, even in --dir mode
        self.hosts = hosts
        self.robots = robots
        self.cache: dict[str, Verdict] = {}
        self.known: dict[str, Fetched] = {}  # pages already fetched by the crawl

    def is_internal(self, url: str) -> bool:
        return urllib.parse.urlsplit(url).netloc in self.hosts

    def check(self, url: str) -> Verdict:
        if url in self.cache:
            return self.cache[url]
        verdict = self._check(url)
        self.cache[url] = verdict
        return verdict

    def _check(self, url: str) -> Verdict:
        internal = self.is_internal(url)
        if url in self.known:
            fetched = self.known[url]
            return self._judge(fetched, internal)
        if internal and self.robots is not None and not self.robots.allowed(url):
            return Verdict("robots", detail="disallowed by robots.txt")
        source = self.source if internal else self.http
        res = source.request("HEAD", url)
        retry = res.status in GET_FALLBACK or (res.status is None and not internal)
        if retry:
            res = source.request("GET", url)
        return self._judge(res, internal)

    @staticmethod
    def _judge(res: Fetched, internal: bool) -> Verdict:
        if res.status is None:
            return Verdict("broken", None, res.error or "request failed")
        if res.status < 400:
            return Verdict("ok", res.status, size=res.size)
        if not internal and res.status in BLOCKED:
            return Verdict("blocked", res.status, f"HTTP {res.status}")
        return Verdict("broken", res.status, f"HTTP {res.status}")

    def size_of(self, url: str) -> int | None:
        """Bytes of a same-site resource: Content-Length, else a capped GET."""
        verdict = self.check(url)
        if verdict.kind != "ok":
            return None
        if verdict.size is None:
            res = self.source.request("GET", url, read=True, cap=SIZE_CAP)
            verdict.size = res.size
        return verdict.size


# --- crawl ----------------------------------------------------------------------------------


@dataclass
class CrawledPage:
    url: str
    fetched: Fetched
    parsed: _parse.ParsedPage
    base: str  # URL that relative links resolve against


@dataclass
class CrawlResult:
    pages: list[CrawledPage] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)
    start_error: str | None = None


def normalize(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    path = parts.path or "/"
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, parts.query, ""))


def is_unsafe(url: str) -> bool:
    parts = urllib.parse.urlsplit(url)
    return bool(UNSAFE.search(parts.path + ("?" + parts.query if parts.query else "")))


def looks_like_page(url: str) -> bool:
    ext = os.path.splitext(urllib.parse.urlsplit(url).path)[1].lower()
    return ext not in NON_PAGE_EXTS


def crawl(
    source: HttpSource | DirSource,
    start: str,
    checker: LinkChecker,
    max_pages: int,
) -> CrawlResult:
    result = CrawlResult()
    queue: deque[str] = deque([normalize(start)])
    seen = {queue[0]}
    unsafe_seen: set[str] = set()
    robots_blocked: list[str] = []
    while queue and len(result.pages) < max_pages:
        url = queue.popleft()
        robots = checker.robots
        if robots is not None and not robots.allowed(url):
            robots_blocked.append(url)
            continue
        res = source.request("GET", url, read=True)
        final = normalize(res.final_url)
        checker.known[url] = res
        checker.known[final] = res
        if not res.ok:
            if not result.pages and url == normalize(start):
                result.start_error = res.error or f"HTTP {res.status}"
            continue
        if url == normalize(start) and not checker.is_internal(final):
            host = urllib.parse.urlsplit(final).netloc
            checker.hosts.add(host)  # e.g. example.com redirecting to www.example.com
            if isinstance(source, HttpSource):
                scheme = urllib.parse.urlsplit(final).scheme
                checker.robots = Robots.load(source, f"{scheme}://{host}")
            result.notes.append(Note(f"start URL redirected to {final}; treated as the same site"))
        if not checker.is_internal(final):
            continue  # redirected off-site: reported as a link, not crawled
        if not res.is_html:
            continue
        if final != url and final in seen:
            continue
        seen.add(final)
        parsed = _parse.parse_html(res.body.decode("utf-8", "replace"))
        base = urllib.parse.urljoin(final, parsed.base) if parsed.base else final
        result.pages.append(CrawledPage(final, res, parsed, base))
        for ref in parsed.refs:
            if ref.kind != "a":
                continue
            target = resolve(base, ref.raw)
            if target is None or not checker.is_internal(target):
                continue
            if is_unsafe(target):
                unsafe_seen.add(target)
                continue
            if looks_like_page(target) and target not in seen:
                seen.add(target)
                queue.append(target)
    if queue:
        result.notes.append(
            Note(f"page cap reached: {len(queue)} discovered page(s) were not crawled")
        )
    for url in unsafe_seen:
        result.notes.append(Note(f"not followed (logout/delete-style link): {url}"))
    for url in robots_blocked:
        result.notes.append(Note(f"not crawled (disallowed by robots.txt): {url}"))
    if checker.robots is not None and checker.robots.note:
        result.notes.append(Note(checker.robots.note + "; nothing was crawled"))
    if not result.pages and result.start_error is None:
        result.start_error = "the start page is not crawlable (blocked by robots.txt or not HTML)"
    return result


def resolve(base: str, raw: str) -> str | None:
    """Absolute http(s) URL without fragment, or None for mailto:, tel:, javascript: and so on."""
    raw = raw.strip()
    if not raw or raw.startswith("#"):
        return None
    full = urllib.parse.urljoin(base, raw)
    if urllib.parse.urlsplit(full).scheme not in ("http", "https"):
        return None
    return normalize(full)
