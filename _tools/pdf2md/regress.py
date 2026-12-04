"""Regression check: convert the PDFs that have hand-made pages on the site and
score each result against its page, with and without the PDF's tags.

    python regress.py               # score table
    python regress.py -v "FY2027"   # plus mismatch details for matching cases

Add a line to CASES when another PDF gets a hand-made page.  The hand-made
pages contain editorial changes, so the scores never reach 100%; what matters
is that a change to the converter does not lower them.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile

import evaluate
from pdf2md import MarkdownRenderer, Options, RenderOptions, convert

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))

BP = "_pages/about/budget-performance/"

# A reference may be a list of places to look: the first that exists is used.
# This year's PAR is par.md until it is archived in its year folder.
CASES = [
    ("FY2027 CJ", "files/usab-cbj-fy2027.pdf", BP + "cj-2027.md"),
    ("FY2024 CJ", "files/usab-fy-2024-cj.pdf", BP + "cj-2024.md"),
    ("FY2023 CJ", "files/usab-fy-2023-cj.pdf", BP + "cj-2023.md"),
    ("FY2026 PAR", "files/usab-par-fy2026.pdf",
     [BP + "par-fy2026/par.md", BP + "par-fy2026/par-fy2026.md", BP + "par.md"]),
    ("FY2023 PAR", "files/usab-par-fy2023.pdf", BP + "par-fy2023/par-fy2023.md"),
    ("FY2022 PAR", "files/usab-par-fy2022.pdf", BP + "par-fy2022/par-fy2022.md"),
    ("FY2021 PAR", "files/usab-par-fy2021.pdf", BP + "par-fy2021/par-fy2021.md"),
]

# Sections left out of the scores: the pages' hand-made contents lists.
IGNORE = ["Contents", "Table of Contents"]

COLUMNS = [
    ("text F1", "text_f1"),
    ("roles", "roles"),
    ("headings", "headings_found"),
    ("h-level", "heading_level"),
    ("cells", "cells_found"),
    ("th/td", "header_cells"),
]


def score(pdf: str, reference: str, use_tags: bool) -> dict:
    doc = convert(pdf, Options(use_tags=use_tags))
    markdown = MarkdownRenderer(RenderOptions()).render(doc)
    fd, path = tempfile.mkstemp(suffix=".md")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(markdown)
        return evaluate.compare(path, reference, IGNORE)
    finally:
        os.unlink(path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-v", "--verbose", metavar="NAME", help="print details for cases whose name contains NAME")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    print(f"{'case':<20}" + "".join(f"{label:>10}" for label, _ in COLUMNS))
    for name, pdf, refs in CASES:
        refs = [refs] if isinstance(refs, str) else refs
        candidates = [os.path.join(ROOT, r) for r in refs]
        pdf = os.path.join(ROOT, pdf)
        ref = next((r for r in candidates if os.path.isfile(r)), candidates[-1])
        if not (os.path.isfile(pdf) and os.path.isfile(ref)):
            print(f"{name:<20}  (missing {pdf if not os.path.isfile(pdf) else ref})")
            continue
        for use_tags in (True, False):
            label = f"{name}{'' if use_tags else ' no-tags'}"
            result = score(pdf, ref, use_tags)
            print(f"{label:<20}" + "".join(f"{evaluate.pc(result[key]):>10}" for _, key in COLUMNS))
            if args.verbose and args.verbose.lower() in label.lower():
                evaluate.print_details(result)
                print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
