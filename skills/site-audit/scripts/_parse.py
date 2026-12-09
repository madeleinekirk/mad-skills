"""HTML extraction for site-audit. One pass with html.parser; no checks happen here.

Helper module (leading underscore): imported by audit.py and _checks.py, not run directly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

SKIP_INPUT_TYPES = {"hidden", "submit", "reset", "button", "image"}
_HEADING = re.compile(r"^h([1-6])$")


@dataclass
class Ref:
    """A URL found in the page that the link checks should resolve."""

    kind: str  # "a" for links, "img" for images, "asset" for stylesheets and scripts
    raw: str
    line: int


@dataclass
class Img:
    src: str
    alt: str | None
    role: str
    line: int


@dataclass
class Anchor:
    href: str
    text: str
    line: int


@dataclass
class Control:
    tag: str
    type: str
    id: str
    labelled: bool  # wrapped in a <label> or has aria-label / aria-labelledby
    line: int
    hidden: bool = False  # aria-hidden, hidden attribute or display:none: not a visible field


@dataclass
class ColorPair:
    where: str
    fg: str
    bg: str
    line: int


@dataclass
class ParsedPage:
    has_html: bool = False
    lang: str = ""
    base: str = ""
    titles: list[str] = field(default_factory=list)
    description: str | None = None
    og_title: str | None = None
    og_image: str | None = None
    viewport: str | None = None
    canonical: str | None = None
    has_icon: bool = False
    headings: list[tuple[int, str, int]] = field(default_factory=list)  # level, text, line
    imgs: list[Img] = field(default_factory=list)
    anchors: list[Anchor] = field(default_factory=list)
    controls: list[Control] = field(default_factory=list)
    label_for: set[str] = field(default_factory=set)
    refs: list[Ref] = field(default_factory=list)
    style_blocks: list[tuple[str, int]] = field(default_factory=list)
    color_pairs: list[ColorPair] = field(default_factory=list)
    partial_colors: int = 0  # elements that set only one of color / background
    has_linked_css: bool = False


def css_decls(text: str) -> dict[str, str]:
    """Split "a: b; c: d" into a dict with lowercase keys. Good enough for simple rules."""
    out: dict[str, str] = {}
    for part in text.split(";"):
        key, sep, value = part.partition(":")
        if sep and key.strip():
            out[key.strip().lower()] = value.strip()
    return out


_COLOR_TOKEN = re.compile(r"#[0-9a-fA-F]{3,8}\b|(?:rgba?|hsla?)\([^)]*\)|\b[a-zA-Z]+\b")


def background_value(decls: dict[str, str]) -> str | None:
    """The colour of `background-color`, or the first colour-looking token of `background`."""
    if "background-color" in decls:
        return decls["background-color"]
    shorthand = decls.get("background")
    if shorthand is None:
        return None
    if "gradient" in shorthand or "url(" in shorthand:
        return shorthand  # left for the caller to report as unresolved
    match = _COLOR_TOKEN.search(shorthand)
    return match.group(0) if match else shorthand


class _Extractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.page = ParsedPage()
        self._capture: str | None = None  # "title" or "style"
        self._capture_line = 0
        self._buf: list[str] = []
        self._in_script = False
        self._svg = 0
        self._label = 0
        self._heading: tuple[int, int] | None = None
        self._heading_buf: list[str] = []
        self._anchor: tuple[str, int] | None = None
        self._anchor_buf: list[str] = []
        self._anchor_label = ""

    # -- helpers -----------------------------------------------------------------------

    def _line(self) -> int:
        return self.getpos()[0]

    def _close_anchor(self) -> None:
        if self._anchor is None:
            return
        href, line = self._anchor
        text = self._anchor_label or " ".join("".join(self._anchor_buf).split())
        self.page.anchors.append(Anchor(href, text, line))
        self._anchor = None
        self._anchor_buf = []
        self._anchor_label = ""

    def _style_attr(self, tag: str, style: str, line: int) -> None:
        decls = css_decls(style)
        fg = decls.get("color")
        bg = background_value(decls)
        if fg and bg:
            self.page.color_pairs.append(ColorPair(f"style on <{tag}>", fg, bg, line))
        elif fg or bg:
            self.page.partial_colors += 1

    # -- parser callbacks --------------------------------------------------------------

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        line = self._line()
        page = self.page
        if "style" in a and tag not in ("script", "style"):
            self._style_attr(tag, a["style"], line)
        if tag == "svg":
            self._svg += 1
        elif tag == "html":
            page.has_html = True
            page.lang = a.get("lang", "").strip()
        elif tag == "base" and a.get("href") and not page.base:
            page.base = a["href"].strip()
        elif tag == "title" and not self._svg:
            self._capture, self._capture_line, self._buf = "title", line, []
        elif tag == "style":
            self._capture, self._capture_line, self._buf = "style", line, []
        elif tag == "script":
            self._in_script = True
            if a.get("src"):
                page.refs.append(Ref("asset", a["src"].strip(), line))
        elif tag == "meta":
            self._meta(a)
        elif tag == "link":
            self._link(a, line)
        elif tag == "img":
            self._img(a, line)
        elif tag == "a" and a.get("href", "").strip():
            self._close_anchor()  # a new <a> closes an open one, as browsers do
            self._anchor = (a["href"].strip(), line)
            self._anchor_label = " ".join(a.get("aria-label", "").split())
            page.refs.append(Ref("a", a["href"].strip(), line))
        elif tag == "label":
            self._label += 1
            if a.get("for", "").strip():
                page.label_for.add(a["for"].strip())
        elif tag in ("input", "select", "textarea"):
            self._control(tag, a, line)
        elif _HEADING.match(tag):
            self._heading = (int(tag[1]), line)
            self._heading_buf = []

    def _meta(self, a: dict[str, str]) -> None:
        name = a.get("name", "").strip().lower()
        prop = a.get("property", "").strip().lower()
        content = a.get("content", "").strip()
        page = self.page
        if name == "description" and page.description is None:
            page.description = content
        elif name == "viewport" and page.viewport is None:
            page.viewport = content
        elif prop == "og:title" and page.og_title is None:
            page.og_title = content
        elif prop == "og:image" and page.og_image is None:
            page.og_image = content

    def _link(self, a: dict[str, str], line: int) -> None:
        rel = a.get("rel", "").lower().split()
        href = a.get("href", "").strip()
        if "canonical" in rel and self.page.canonical is None:
            self.page.canonical = href
        if "icon" in rel or "apple-touch-icon" in rel:
            self.page.has_icon = True
        if "stylesheet" in rel and href:
            self.page.has_linked_css = True
            self.page.refs.append(Ref("asset", href, line))

    def _img(self, a: dict[str, str], line: int) -> None:
        src = a.get("src", "").strip()
        self.page.imgs.append(Img(src, a.get("alt"), a.get("role", "").strip().lower(), line))
        if src:
            self.page.refs.append(Ref("img", src, line))
        if self._anchor is not None and not self._anchor_label and a.get("alt"):
            self._anchor_buf.append(" " + a["alt"] + " ")

    def _control(self, tag: str, a: dict[str, str], line: int) -> None:
        kind = a.get("type", "text").strip().lower() if tag == "input" else tag
        if tag == "input" and kind in SKIP_INPUT_TYPES:
            return
        labelled = bool(
            self._label or a.get("aria-label", "").strip() or a.get("aria-labelledby", "").strip()
        )
        style = re.sub(r"\s+", "", a.get("style", "").lower())
        hidden = (
            a.get("aria-hidden", "").strip().lower() == "true"
            or "hidden" in a
            or "display:none" in style
            or "visibility:hidden" in style
        )
        self.page.controls.append(
            Control(tag, kind, a.get("id", "").strip(), labelled, line, hidden)
        )

    def handle_endtag(self, tag: str) -> None:
        page = self.page
        if tag == "svg":
            self._svg = max(0, self._svg - 1)
        elif tag == "title" and self._capture == "title":
            page.titles.append(" ".join("".join(self._buf).split()))
            self._capture = None
        elif tag == "style" and self._capture == "style":
            page.style_blocks.append(("".join(self._buf), self._capture_line))
            self._capture = None
        elif tag == "script":
            self._in_script = False
        elif tag == "a":
            self._close_anchor()
        elif tag == "label":
            self._label = max(0, self._label - 1)
        elif _HEADING.match(tag) and self._heading is not None:
            level, line = self._heading
            page.headings.append((level, " ".join("".join(self._heading_buf).split()), line))
            self._heading = None

    def handle_data(self, data: str) -> None:
        if self._capture:
            self._buf.append(data)
            return
        if self._in_script:
            return
        if self._heading is not None:
            self._heading_buf.append(data)
        if self._anchor is not None:
            self._anchor_buf.append(data)

    def close(self) -> None:
        super().close()
        self._close_anchor()


def parse_html(text: str) -> ParsedPage:
    parser = _Extractor()
    parser.feed(text)
    parser.close()
    return parser.page
