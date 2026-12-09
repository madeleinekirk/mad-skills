#!/usr/bin/env python3
"""Extract the keywords of a job posting and report where your materials cover them.

Keywords are the most frequent meaningful words and two-word phrases in the posting (a
stop-word and generic-job-word filter, plus light stemming so "pipelines" matches
"pipeline"). For each one the report says whether it appears in the resume bullets, the cover
letter and the profile, and gives a status:

  covered         used in the bullets or the letter, and in your profile
  mentioned       used in the bullets or the letter but not in your profile (for example the
                  company name, or a gap the letter states plainly)
  unused          in your profile but not used yet: consider working it in, truthfully
  gap             not in your profile: do not add it to your materials

The report is information, not a pass/fail gate. Use --out to write it to keywords.md.

Exit codes: 0 report produced, 2 bad usage or an unsafe --out path.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

from _common import default_profile_path, die, drop_gap_sections, read_text, refuse_in_repo

_STOP_TEXT = """
    a about above across after all also am an and any are as at be because been before being
    both but by can could did do does doing down during each either else etc few for from
    further had has have having he her here hers him his how i if in into is it its just may me
    more most must my no nor not of off on once only or other our ours out over own per same
    shall she should so some such than that the their theirs them then there these they this
    those through to too under until up us very was we were what when where which while who whom
    why will with within without would you your yours able including include includes plus via
    experience experienced years year work working works role roles team teams company job jobs
    ability skills skill strong good great excellent knowledge understanding preferred required
    requirements requirement responsibilities qualifications nice looking join help helps build
    builds building support new use used using ensure make makes opportunity opportunities
    candidate candidates position positions equal employer benefits salary apply application
    different related relevant ideal well like need needs keep keeps runs run turn turns hands
    similar maintain define defines review reviews
"""
STOPWORDS = frozenset(_STOP_TEXT.split())
# A tool or product name is usually capitalised mid-sentence ("with Terraform") or all caps.
PROPER_RE = re.compile(r"(?<=[a-z,;(] )([A-Z][A-Za-z0-9+#]*)|\b([A-Z]{2,}[A-Za-z0-9+#]*)\b")
PROPER_BOOST = 2
WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9+#.]*")


def tokens(text: str) -> list[str]:
    return [w.rstrip(".").lower() for w in WORD_RE.findall(text) if w.rstrip(".")]


def stem(word: str) -> str:
    for suffix in ("ing", "ed"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            break
    else:
        if word.endswith("es") and len(word) > 4 and word[-3] in "sxh":
            word = word[:-2]
        elif word.endswith("s") and not word.endswith("ss") and len(word) > 3:
            word = word[:-1]
    if word.endswith("e") and len(word) > 4:
        word = word[:-1]
    return word


def stem_string(text: str) -> str:
    return " " + " ".join(stem(t) for t in tokens(text)) + " "


def extract_keywords(posting: str, top: int) -> list[tuple[str, int]]:
    """Return up to `top` (keyword, count) pairs, most frequent first, ties by first position."""
    words = tokens(posting)
    proper = {stem(m.group().lower()) for m in PROPER_RE.finditer(posting)}
    stems = [stem(w) for w in words]
    uni: Counter[str] = Counter()
    first: dict[str, int] = {}
    shown: dict[str, str] = {}
    for i, (word, st) in enumerate(zip(words, stems, strict=True)):
        if word in STOPWORDS or len(word) < 2 or word.isdigit():
            continue
        uni[st] += 1
        first.setdefault(st, i)
        shown.setdefault(st, word)
    bi: Counter[str] = Counter()
    for i in range(len(words) - 1):
        a, b = words[i], words[i + 1]
        if a in STOPWORDS or b in STOPWORDS:
            continue
        key = f"{stems[i]} {stems[i + 1]}"
        bi[key] += 1
        first.setdefault(key, i)
        shown.setdefault(key, f"{a} {b}")
    scored = [(k, c + (PROPER_BOOST if k in proper else 0)) for k, c in uni.items()] + [
        (k, c) for k, c in bi.items() if c >= 2
    ]
    scored.sort(key=lambda kc: (-kc[1], first[kc[0]]))
    return [(shown[k], c) for k, c in scored[:top]]


def covered_in(keyword: str, haystack: str) -> bool:
    key = " ".join(stem(t) for t in tokens(keyword))
    return f" {key} " in haystack


def build_report(
    posting: str, profile: str, bullets: str | None, letter: str | None, top: int
) -> dict:
    rows = []
    hay = {
        "bullets": stem_string(bullets or ""),
        "letter": stem_string(letter or ""),
        "profile": stem_string(profile),
    }
    for keyword, count in extract_keywords(posting, top):
        in_bullets = covered_in(keyword, hay["bullets"])
        in_letter = covered_in(keyword, hay["letter"])
        in_profile = covered_in(keyword, hay["profile"])
        if (in_bullets or in_letter) and in_profile:
            status = "covered"
        elif in_bullets or in_letter:
            status = "mentioned"  # used, but not in your profile (the company name, a named gap)
        elif in_profile:
            status = "unused"
        else:
            status = "gap"
        rows.append(
            {
                "keyword": keyword,
                "count": count,
                "bullets": in_bullets,
                "letter": in_letter,
                "profile": in_profile,
                "status": status,
            }
        )
    summary = Counter(r["status"] for r in rows)
    return {"rows": rows, "summary": dict(summary)}


def render(report: dict) -> str:
    mark = {True: "yes", False: "no"}
    s = report["summary"]
    lines = [
        "# Keywords",
        "",
        f"{len(report['rows'])} posting keywords: {s.get('covered', 0)} covered, "
        f"{s.get('mentioned', 0)} mentioned but not in your profile, "
        f"{s.get('unused', 0)} in your profile but unused, {s.get('gap', 0)} gaps "
        "(not in your profile; do not add them to your materials).",
        "",
        "| Keyword | In posting | Bullets | Letter | Profile | Status |",
        "|---|---|---|---|---|---|",
    ]
    for r in report["rows"]:
        lines.append(
            f"| {r['keyword']} | {r['count']}x | {mark[r['bullets']]} | {mark[r['letter']]} | "
            f"{mark[r['profile']]} | {r['status']} |"
        )
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0],
        epilog="Exit 0: report produced. 2: bad usage or unsafe --out path.",
    )
    parser.add_argument("--posting", type=Path, required=True, help="job posting text file")
    parser.add_argument(
        "--profile",
        type=Path,
        help="profile.md (default: $JOB_TAILOR_PROFILE or ~/.config/job-tailor/profile.md)",
    )
    parser.add_argument("--bullets", type=Path, help="resume-bullets.md")
    parser.add_argument("--letter", type=Path, help="cover-letter.md")
    parser.add_argument(
        "--dir",
        type=Path,
        help="folder holding resume-bullets.md and "
        "cover-letter.md (used when --bullets/--letter are not given)",
    )
    parser.add_argument("--top", type=int, default=25, help="how many keywords (default 25)")
    parser.add_argument(
        "--out",
        type=Path,
        help="write the Markdown report here (e.g. keywords.md); refused inside a git repository",
    )
    parser.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.top < 1:
        die("--top must be at least 1")
    bullets_path, letter_path = args.bullets, args.letter
    if args.dir:
        bullets_path = bullets_path or args.dir / "resume-bullets.md"
        letter_path = letter_path or args.dir / "cover-letter.md"
    posting = read_text(args.posting, "posting")
    profile = drop_gap_sections(read_text(args.profile or default_profile_path(), "profile"))
    bullets = read_text(bullets_path, "resume bullets") if bullets_path else None
    letter = read_text(letter_path, "cover letter") if letter_path else None
    report = build_report(posting, profile, bullets, letter, args.top)
    markdown = render(report)
    if args.out:
        refuse_in_repo(args.out.parent, "output folder")
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(markdown, encoding="utf-8")
    print(json.dumps(report, indent=2) if args.json else markdown, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
