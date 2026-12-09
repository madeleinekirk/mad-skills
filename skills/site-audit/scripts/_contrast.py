"""Colour parsing and WCAG contrast ratio for site-audit. Helper module, not run directly.

Only colours that can be read from the CSS text are resolved: hex, rgb(), rgba() with alpha 1
and a short list of named colours. Everything else (var(), hsl(), gradients, inherited colours)
is reported as unresolved by the caller, never guessed. Full contrast checking needs a browser.
"""

from __future__ import annotations

import re

Color = tuple[int, int, int]

NAMED: dict[str, Color] = {
    "black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0),
    "green": (0, 128, 0), "blue": (0, 0, 255), "yellow": (255, 255, 0),
    "orange": (255, 165, 0), "purple": (128, 0, 128), "gray": (128, 128, 128),
    "grey": (128, 128, 128), "silver": (192, 192, 192), "maroon": (128, 0, 0),
    "navy": (0, 0, 128), "teal": (0, 128, 128), "olive": (128, 128, 0),
    "lime": (0, 255, 0), "aqua": (0, 255, 255), "cyan": (0, 255, 255),
    "fuchsia": (255, 0, 255), "magenta": (255, 0, 255), "pink": (255, 192, 203),
    "brown": (165, 42, 42), "gold": (255, 215, 0), "lightgray": (211, 211, 211),
    "lightgrey": (211, 211, 211), "darkgray": (169, 169, 169), "darkgrey": (169, 169, 169),
    "lightblue": (173, 216, 230), "darkblue": (0, 0, 139), "darkgreen": (0, 100, 0),
    "darkred": (139, 0, 0), "crimson": (220, 20, 60), "coral": (255, 127, 80),
    "lightyellow": (255, 255, 224), "whitesmoke": (245, 245, 245),
}  # fmt: skip

_HEX = re.compile(r"^#([0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})$")
_FUNC = re.compile(r"^rgba?\(\s*(.+?)\s*\)$")


def parse_color(value: str) -> Color | None:
    """An opaque colour as (r, g, b), or None when it cannot be resolved from the text."""
    text = re.sub(r"!important", "", value.strip().lower()).strip()
    if text in NAMED:
        return NAMED[text]
    match = _HEX.match(text)
    if match:
        digits = match.group(1)
        if len(digits) in (3, 4):
            digits = "".join(ch * 2 for ch in digits)
        if len(digits) == 8:
            if digits[6:] != "ff":
                return None
            digits = digits[:6]
        return int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16)
    func = _FUNC.match(text)
    if func:
        parts = [p for p in re.split(r"[\s,/]+", func.group(1)) if p]
        if len(parts) == 4 and parts[3] not in ("1", "1.0", "100%"):
            return None
        if len(parts) not in (3, 4):
            return None
        try:
            rgb = tuple(
                round(float(p[:-1]) * 2.55) if p.endswith("%") else round(float(p))
                for p in parts[:3]
            )
        except ValueError:
            return None
        if all(0 <= c <= 255 for c in rgb):
            return rgb[0], rgb[1], rgb[2]
    return None


def luminance(color: Color) -> float:
    def channel(c: int) -> float:
        s = c / 255
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(c) for c in color)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(fg: Color, bg: Color) -> float:
    lighter, darker = sorted((luminance(fg), luminance(bg)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_COMMENT = re.compile(r"/\*.*?\*/", re.S)


def css_rules(text: str) -> list[tuple[str, str]]:
    """(selector, declaration text) for each simple rule; also finds rules inside @media."""
    out = []
    for match in _RULE.finditer(_COMMENT.sub("", text)):
        selector = " ".join(match.group(1).split())
        if selector and not selector.startswith("@"):
            out.append((selector, match.group(2)))
    return out
