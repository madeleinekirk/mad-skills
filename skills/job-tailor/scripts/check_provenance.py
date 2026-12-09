#!/usr/bin/env python3
"""Check that resume bullets and a cover letter only claim what the profile supports.

Every number, date, employer, school and proper name in resume-bullets.md and cover-letter.md
is looked up, in this order:

  1. in the profile                       -> verified, not listed
  2. only in the posting (--posting)      -> "from posting": a reference to the job, not a
                                             claim about you. A warning in resume bullets
                                             (bullets describe your own experience), info in
                                             the cover letter (naming the company is fine).
  3. in neither                           -> error (possible invented fact)

Also checks the length limits: cover letter under 350 words, 5 to 8 resume bullets.

This is a token check. It cannot verify claims written in words ("led a team", "expert in"),
numbers spelled out ("three"), or a sentence at the start of a line that begins with a
single-word employer. Read the bullets yourself.

Exit codes: 0 no errors (warnings allowed), 1 at least one error, 2 bad usage.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from _common import default_profile_path, drop_gap_sections, read_text

MONTHS = "|".join(
    ["Jan(?:uary)?", "Feb(?:ruary)?", "Mar(?:ch)?", "Apr(?:il)?", "May", "June?", "July?",
     "Aug(?:ust)?", "Sep(?:t(?:ember)?)?", "Oct(?:ober)?", "Nov(?:ember)?", "Dec(?:ember)?"]
)  # fmt: skip
DATE_RE = re.compile(rf"\b({MONTHS})\.?,?\s+(\d{{4}})\b")
NUMBER_RE = re.compile(r"(?<![\w.])\$?\d[\d,]*(?:\.\d+)?(?:\s?%|\s?[kmbx]\b|\+)?", re.IGNORECASE)
_TOKEN = r"[A-Z][A-Za-z0-9&+#'’-]*(?:\.[A-Za-z0-9][A-Za-z0-9&+#'’-]*)*"
ENTITY_RE = re.compile(rf"{_TOKEN}(?:\s+(?:of\s+)?{_TOKEN})*")
SCHOOL_RE = re.compile(r"\b(University|College|Institute|School|Academy|Polytechnic)\b")
EMPLOYER_RE = re.compile(
    r"\b(Inc|LLC|Ltd|Corp|Co|Company|Labs|Group|Analytics|Logistics|Robotics|Systems|"
    r"Technologies|Industries|Partners|Solutions|Bank|Hospital|Agency)\b"
)
IGNORE_WORDS = frozenset(
    [
        "i",
        "i'm",
        "i've",
        "i'd",
        "i'll",
        "the",
        "a",
        "an",
        "in",
        "at",
        "on",
        "my",
        "this",
        "that",
        "as",
        "for",
        "with",
        "and",
        "but",
        "or",
        "if",
        "it",
        "our",
        "we",
        "you",
        "your",
        "their",
        "his",
        "her",
        "also",
        "over",
        "across",
        "using",
        "during",
        "after",
        "before",
        "why",
        "dear",
        "hi",
        "hello",
        "sincerely",
        "regards",
        "best",
        "thanks",
        "thank",
        "hiring",
        "manager",
        "team",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "present",
    ]
)
LIST_MARKER_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
MAX_LETTER_WORDS = 349  # "under 350 words"
BULLET_RANGE = (5, 8)


@dataclass
class Finding:
    file: str
    kind: str  # number, date, school, employer, name, length
    text: str
    source: str  # posting, missing, length
    severity: str  # error, warning, info


def clean(text: str, keep_headings: bool = False) -> str:
    """Drop what is not prose: HTML comments, URLs, list markers and, for the output files,
    headings (the profile and posting keep theirs: employers and dates live in headings)."""
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.DOTALL)
    text = re.sub(r"https?://\S+", " ", text)
    lines = []
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            if not keep_headings:
                continue
            line = line.lstrip("# \t")
        lines.append(LIST_MARKER_RE.sub("", line))
    return "\n".join(lines)


def norm(text: str) -> str:
    """Lowercase; keep letters, digits and + # & and dots between alphanumerics."""
    text = text.lower().replace("’", "'")
    text = re.sub(r"(?<![a-z0-9])\.|\.(?![a-z0-9])", " ", text)
    text = re.sub(r"'s\b", "", text)
    return " ".join(re.sub(r"[^a-z0-9+#&.]+", " ", text).split())


def norm_date(month: str, year: str) -> str:
    return f"{month[:3].lower()} {year}"


def norm_number(raw: str) -> str:
    value = re.sub(r"[\s$,]", "", raw.lower())
    return value[:-1] if value.endswith("+") else value


def extract_dates(text: str) -> tuple[list[str], str]:
    """Return month-year dates found and the text with them blanked out."""
    found = [norm_date(m.group(1), m.group(2)) for m in DATE_RE.finditer(text)]
    return found, DATE_RE.sub(" ", text)


def extract_numbers(text: str) -> list[tuple[str, str]]:
    return [(m.group().strip(), norm_number(m.group())) for m in NUMBER_RE.finditer(text)]


def _strip_ignored(words: list[str]) -> list[str]:
    while words and words[0].lower() in IGNORE_WORDS:
        words = words[1:]
    while words and words[-1].lower() in IGNORE_WORDS:
        words = words[:-1]
    return words


def extract_entities(text: str) -> list[tuple[list[str], bool]]:
    """Capitalised phrases as (words, starts_a_sentence)."""
    found = []
    for match in ENTITY_RE.finditer(text):
        prefix = text[: match.start()].rstrip(" \t")
        at_start = not prefix or prefix[-1] in ".!?:\n"
        words = [re.sub(r"['’](?:s|m|ve|d|ll)$", "", w) for w in match.group().split()]
        words = _strip_ignored(words)
        if words:
            found.append((words, at_start))
    return found


def kind_of(phrase: str) -> str:
    if SCHOOL_RE.search(phrase):
        return "school"
    if EMPLOYER_RE.search(phrase):
        return "employer"
    return "name"


class Source:
    """What one reference document (profile or posting) contains, in normalised form."""

    def __init__(self, text: str) -> None:
        text = clean(text, keep_headings=True)
        self.dates, rest = extract_dates(text)
        self.numbers = {n for _, n in extract_numbers(rest)}
        self.haystack = f" {norm(rest)} "
        self.date_set = set(self.dates)

    def has_phrase(self, phrase: str) -> bool:
        return f" {norm(phrase)} " in self.haystack


def _status(in_profile: bool, in_posting: bool) -> str:
    if in_profile:
        return "profile"
    return "posting" if in_posting else "missing"


def _worst(statuses: list[str]) -> str:
    for level in ("missing", "posting"):
        if level in statuses:
            return level
    return "profile"


def phrase_status(phrase: str, profile: Source, posting: Source | None) -> str:
    return _status(profile.has_phrase(phrase), posting is not None and posting.has_phrase(phrase))


def check_text(
    name: str, text: str, profile: Source, posting: Source | None, is_bullets: bool
) -> tuple[list[Finding], int]:
    """Findings for one output file and the number of items verified against the profile."""
    text = clean(text)
    findings: dict[tuple[str, str], Finding] = {}
    verified = 0

    def record(kind: str, shown: str, status: str) -> None:
        nonlocal verified
        if status == "profile":
            verified += 1
            return
        severity = "error" if status == "missing" else ("warning" if is_bullets else "info")
        findings.setdefault((kind, shown.lower()), Finding(name, kind, shown, status, severity))

    dates, rest = extract_dates(text)
    for date in dates:
        status = _status(date in profile.date_set, posting is not None and date in posting.date_set)
        record("date", date, status)
    for shown, value in extract_numbers(rest):
        in_posting = posting is not None and value in posting.numbers
        record("number", shown, _status(value in profile.numbers, in_posting))
    for words, at_start in extract_entities(rest):
        phrase = " ".join(words)
        status = phrase_status(phrase, profile, posting)
        kind = kind_of(phrase)
        if status == "missing" and at_start:
            words = words[1:]  # the first word may just be a capitalised verb
            if not words:
                continue
            phrase = " ".join(words)
            kind = kind_of(phrase)
            status = phrase_status(phrase, profile, posting)
        elif at_start and len(words) == 1:
            continue
        if status == "missing" and len(words) > 1 and kind == "name":
            parts = [phrase_status(w, profile, posting) for w in words]
            status = _worst(parts)
        record(kind, phrase, status)
    return list(findings.values()), verified


def count_words(text: str) -> int:
    return len(re.findall(r"\b[\w'’-]+\b", clean(text)))


def count_bullets(text: str) -> int:
    return sum(1 for line in text.splitlines() if LIST_MARKER_RE.match(line))


def length_findings(bullets: str | None, letter: str | None) -> list[Finding]:
    out = []
    if bullets is not None:
        n = count_bullets(bullets)
        if not BULLET_RANGE[0] <= n <= BULLET_RANGE[1]:
            out.append(
                Finding(
                    "resume-bullets.md", "length", f"{n} bullets, want 5 to 8", "length", "error"
                )
            )
    if letter is not None:
        n = count_words(letter)
        if n > MAX_LETTER_WORDS:
            out.append(
                Finding(
                    "cover-letter.md", "length", f"{n} words, want under 350", "length", "error"
                )
            )
    return out


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0],
        epilog="Exit 0: no errors. 1: at least one error. 2: bad usage.",
    )
    parser.add_argument(
        "--profile",
        type=Path,
        help="profile.md (default: $JOB_TAILOR_PROFILE or ~/.config/job-tailor/profile.md)",
    )
    parser.add_argument(
        "--posting",
        type=Path,
        help="job posting text; names and numbers in it "
        "are reported as 'from posting' instead of errors",
    )
    parser.add_argument("--bullets", type=Path, help="resume-bullets.md")
    parser.add_argument("--letter", type=Path, help="cover-letter.md")
    parser.add_argument(
        "--dir",
        type=Path,
        help="folder holding resume-bullets.md and "
        "cover-letter.md (used when --bullets/--letter are not given)",
    )
    parser.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    return parser


def render(findings: list[Finding], verified: int, args: argparse.Namespace, ok: bool) -> str:
    lines = [f"# Provenance check: {'PASS' if ok else 'FAIL'}", ""]
    lines.append(f"- Profile: `{args.profile}`")
    lines.append(f"- Posting: `{args.posting}`" if args.posting else "- Posting: not given")
    errors = sum(f.severity == "error" for f in findings)
    warns = sum(f.severity == "warning" for f in findings)
    infos = sum(f.severity == "info" for f in findings)
    lines.append(
        f"- {verified} items verified in the profile; {errors} errors, {warns} warnings, "
        f"{infos} from posting (info)"
    )
    if findings:
        lines += ["", "| Severity | File | Kind | Text | Why |", "|---|---|---|---|---|"]
        order = {"error": 0, "warning": 1, "info": 2}
        for f in sorted(findings, key=lambda x: (order[x.severity], x.file, x.kind)):
            if f.source == "missing":
                why = "not in the profile or the posting: possibly invented"
            elif f.source == "posting":
                why = "from posting" + (
                    ": bullets should describe your own experience"
                    if f.severity == "warning"
                    else ""
                )
            else:
                why = "length limit"
            lines.append(f"| {f.severity} | {f.file} | {f.kind} | {f.text} | {why} |")
    lines += ["", "Token check only: read the bullets yourself for claims written in words."]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.profile = args.profile or default_profile_path()
    bullets_path, letter_path = args.bullets, args.letter
    if args.dir:
        bullets_path = bullets_path or args.dir / "resume-bullets.md"
        letter_path = letter_path or args.dir / "cover-letter.md"
    if not bullets_path and not letter_path:
        parser.error("give --bullets and/or --letter (or --dir)")

    profile = Source(drop_gap_sections(read_text(args.profile, "profile")))
    posting = Source(read_text(args.posting, "posting")) if args.posting else None
    findings: list[Finding] = []
    verified = 0
    bullets_text = letter_text = None
    if bullets_path:
        bullets_text = read_text(bullets_path, "resume bullets")
        got, ok_count = check_text("resume-bullets.md", bullets_text, profile, posting, True)
        findings += got
        verified += ok_count
    if letter_path:
        letter_text = read_text(letter_path, "cover letter")
        got, ok_count = check_text("cover-letter.md", letter_text, profile, posting, False)
        findings += got
        verified += ok_count
    findings += length_findings(bullets_text, letter_text)

    ok = not any(f.severity == "error" for f in findings)
    if args.json:
        payload = {"ok": ok, "verified": verified, "findings": [asdict(f) for f in findings]}
        print(json.dumps(payload, indent=2))
    else:
        print(render(findings, verified, args, ok))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
