#!/usr/bin/env python3
"""Create an application's output folder and keep the tracker.csv of applications.

  tracker.py outdir --company ACME --role "Data Engineer"   create and print the folder
  tracker.py add --company ... --role ... --fit strong      append one row to tracker.csv

Both live under the output root: $JOB_TAILOR_OUT, else ~/Documents/job-applications (or
--root). A root inside a git repository is refused so personal data never lands in a repo.
tracker.csv columns: date, company, role, link, fit, status. Rows are only ever appended.

Exit codes: 0 done, 2 bad usage or an unsafe path.
"""

from __future__ import annotations

import argparse
import csv
import sys
from datetime import date
from pathlib import Path

from _common import default_out_root, refuse_in_repo, slugify

COLUMNS = ["date", "company", "role", "link", "fit", "status"]
FIT_LEVELS = ("strong", "partial", "weak")


def safe_cell(value: str) -> str:
    """Stop spreadsheet apps from running a cell that starts like a formula."""
    value = " ".join(value.split())
    return "'" + value if value[:1] in ("=", "+", "-", "@") else value


def outdir(root: Path, company: str, role: str) -> Path:
    refuse_in_repo(root, "output root")
    path = root / f"{slugify(company)}-{slugify(role)}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def add_row(root: Path, row: dict[str, str]) -> Path:
    refuse_in_repo(root, "output root")
    root.mkdir(parents=True, exist_ok=True)
    path = root / "tracker.csv"
    new = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        if new:
            writer.writeheader()
        writer.writerow({k: safe_cell(row[k]) for k in COLUMNS})
    return path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0],
        epilog="Exit 0: done. 2: bad usage or unsafe path.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("outdir", "create <company>-<role> under the output root and print its path"),
        ("add", "append a row to tracker.csv"),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument(
            "--root",
            type=Path,
            help="output root (default: $JOB_TAILOR_OUT or ~/Documents/job-applications)",
        )
        p.add_argument("--company", required=True)
        p.add_argument("--role", required=True)
        if name == "add":
            p.add_argument("--link", default="", help="posting URL, or leave empty")
            p.add_argument("--fit", required=True, choices=FIT_LEVELS)
            p.add_argument("--status", default="drafted")
            p.add_argument("--date", default=None, help="YYYY-MM-DD (default: today)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = (args.root or default_out_root()).expanduser()
    if args.command == "outdir":
        print(outdir(root, args.company, args.role))
        return 0
    row = {
        "date": args.date or date.today().isoformat(),
        "company": args.company,
        "role": args.role,
        "link": args.link,
        "fit": args.fit,
        "status": args.status,
    }
    print(f"added to {add_row(root, row)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
