"""Score a generated Markdown file against a hand-made reference.

    python evaluate.py generated.md reference.md [--ignore-heading Contents] [-v]

Both files are rendered to HTML (raw HTML blocks pass through, as in kramdown)
and flattened into words, each tagged with the role of the element it sits in:
heading level, paragraph, list item, table header cell or data cell.  The two
word sequences are aligned and these scores are reported:

  text      share of reference words found, in order (recall) and share of
            generated words that are in the reference (precision)
  roles     of the aligned words, how many have the same role (coarse: heading
            / paragraph / list / table cell; exact: also heading level, th/td)
  headings  reference headings whose text was produced as a heading, and how
            many of those got the same level
  tables    table cell texts found, and agreement on which cells are headers
  inline    bold / italic agreement on aligned words; link targets found

The reference usually contains editorial changes (rewording, split tables),
so 100% is not the goal; the numbers are for comparing converter versions.
"""
from __future__ import annotations

import argparse
import difflib
import os
import re
import sys
import unicodedata
from collections import Counter
from html.parser import HTMLParser

from markdown_it import MarkdownIt

_QUOTES = str.maketrans({"‘": "'", "’": "'", "‚": "'", "‛": "'", "“": '"', "”": '"',
                         "„": '"', "–": "-", "—": "-", "‑": "-", "\u00a0": " "})
_STRIP = "\"'()[]{}.,;:!?*_`<>"


def norm_word(word: str) -> str:
    return unicodedata.normalize("NFKC", word).translate(_QUOTES).lower().strip(_STRIP)


def norm_text(text: str) -> str:
    return " ".join(w for w in (norm_word(x) for x in text.split()) if w)


class Token:
    __slots__ = ("word", "role", "bold", "italic", "link")

    def __init__(self, word, role, bold, italic, link):
        self.word, self.role, self.bold, self.italic, self.link = word, role, bold, italic, link


class Flattener(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, dict]] = []
        self.tokens: list[Token] = []
        self.headings: list[tuple[int, str]] = []
        self.cells: list[tuple[str, bool]] = []
        self.links: list[str] = []
        self.tables = 0
        self._heading: list[str] | None = None
        self._cell: list[str] | None = None

    _VOID = {"br", "hr", "img", "meta", "link", "input", "wbr", "col"}

    def handle_starttag(self, tag, attrs):
        if tag in self._VOID:
            return
        self.stack.append((tag, dict(attrs)))
        if re.fullmatch(r"h[1-6]", tag):
            self._heading = []
        elif tag in ("td", "th"):
            self._cell = []
        elif tag == "table":
            self.tables += 1
        elif tag == "a" and dict(attrs).get("href"):
            self.links.append(dict(attrs)["href"].rstrip("/").lower())

    def handle_endtag(self, tag):
        if tag in self._VOID:
            return
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break
        if re.fullmatch(r"h[1-6]", tag) and self._heading is not None:
            self.headings.append((int(tag[1]), norm_text(" ".join(self._heading))))
            self._heading = None
        elif tag in ("td", "th") and self._cell is not None:
            text = norm_text(" ".join(self._cell))
            if text:
                self.cells.append((text, tag == "th"))
            self._cell = None

    def role(self) -> str:
        tags = [t for t, _ in self.stack]
        for cell in ("th", "td"):
            if cell in tags:
                return cell
        for t in reversed(tags):
            if re.fullmatch(r"h[1-6]", t):
                return t
        if "caption" in tags:
            return "caption"
        if "li" in tags:
            return "li"
        return "p"

    def handle_data(self, data):
        tags = [t for t, _ in self.stack]
        if "script" in tags or "style" in tags:
            return
        role = self.role()
        bold = "strong" in tags or "b" in tags or bool(re.fullmatch(r"h[1-6]|th", role))
        italic = "em" in tags or "i" in tags
        link = None
        for t, a in reversed(self.stack):
            if t == "a":
                link = a.get("href")
                break
        if self._heading is not None:
            self._heading.append(data)
        if self._cell is not None:
            self._cell.append(data)
        for w in data.split():
            n = norm_word(w)
            if n:
                self.tokens.append(Token(n, role, bold, italic, link))


_INCLUDE = re.compile(r"\{%-?\s*include_relative\s+(\S+?)\s*-?%\}")


def expand_includes(text: str, base: str, depth: int = 0) -> str:
    """Put each file named by {% include_relative %} in place of the tag, as
    Jekyll does (the PAR pages are a frame page plus one file per section)."""
    if depth > 5:
        return text

    def put(m: re.Match) -> str:
        path = os.path.join(base, m.group(1))
        if not os.path.isfile(path):
            return " "
        with open(path, encoding="utf-8") as fh:
            body = fh.read()
        return expand_includes(body, os.path.dirname(path), depth + 1)

    return _INCLUDE.sub(put, text)


def load(path: str, ignore: list[str]) -> Flattener:
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            text = text[end + 4:]
    text = expand_includes(text, os.path.dirname(os.path.abspath(path)))
    text = re.sub(r"\{\{.*?\}\}|\{%.*?%\}", " ", text)
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    # kramdown reads a <table> or <figure> up to its closing tag; CommonMark
    # stops at the first blank line and shows the rest as text or code.  Drop
    # blank lines inside them so both read the same block.
    text = re.sub(r"<(table|figure)\b.*?</\1>", lambda m: re.sub(r"\n[ \t]*(?=\n)", "", m.group(0)),
                  text, flags=re.S | re.I)
    # kramdown ends an HTML block at its closing tag; CommonMark only at a
    # blank line.  Add the blank line so Markdown right after </p> still parses.
    text = re.sub(r"(</(?:p|h[1-6]|table|div|ul|ol|blockquote)>[ \t]*\n)(?=[^\n])", r"\1\n", text)
    html = MarkdownIt("commonmark", {"html": True}).enable("table").render(text)
    if ignore:
        html = _drop_sections(html, ignore)
    f = Flattener()
    f.feed(html)
    return f


def _drop_sections(html: str, titles: list[str]) -> str:
    """Remove each section whose heading text matches one of `titles`."""
    wanted = {norm_text(t) for t in titles}
    parts = re.split(r"(<h[1-6][^>]*>.*?</h[1-6]>)", html, flags=re.S)
    out, skip_level = [], None
    for part in parts:
        m = re.match(r"<h([1-6])[^>]*>(.*?)</h[1-6]>", part, flags=re.S)
        if m:
            level = int(m.group(1))
            text = norm_text(re.sub(r"<[^>]+>", "", m.group(2)))
            if skip_level is not None and level <= skip_level:
                skip_level = None
            if text in wanted:
                skip_level = level
                continue
        if skip_level is None:
            out.append(part)
    return "".join(out)


def coarse(role: str) -> str:
    if role.startswith("h") and role[1:].isdigit():
        return "heading"
    if role in ("th", "td"):
        return "cell"
    return role


def compare(generated: str, reference: str, ignore=()) -> dict:
    """Align a generated Markdown file with a reference and compute scores.

    Returns a dict with the summary scores (fractions, see SCORES) plus the
    intermediate data that print_details() uses.
    """
    gen = load(generated, list(ignore))
    ref = load(reference, list(ignore))
    a = [t.word for t in ref.tokens]
    b = [t.word for t in gen.tokens]
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    pairs = [(i + k, j + k) for i, j, n in sm.get_matching_blocks() for k in range(n)]
    matched = len(pairs)

    same_coarse = sum(coarse(ref.tokens[i].role) == coarse(gen.tokens[j].role) for i, j in pairs)
    same_exact = sum(ref.tokens[i].role == gen.tokens[j].role for i, j in pairs)
    plain = [(i, j) for i, j in pairs if coarse(ref.tokens[i].role) in ("p", "li")
             and coarse(gen.tokens[j].role) in ("p", "li")]

    # Pair headings in document order (texts can repeat, e.g. in appendices).
    hm = difflib.SequenceMatcher(None, [t for _, t in ref.headings], [t for _, t in gen.headings],
                                 autojunk=False)
    head_pairs = [(ref.headings[i + k], gen.headings[j + k])
                  for i, j, n in hm.get_matching_blocks() for k in range(n)]

    ref_cells = Counter(t for t, _ in ref.cells)
    gen_cells = Counter(t for t, _ in gen.cells)
    ref_th = {t: h for t, h in ref.cells}
    gen_th = {t: h for t, h in gen.cells}
    common = [t for t in ref_th if t in gen_th]

    def frac(n, d):
        return n / d if d else None

    return {
        "ref": ref, "gen": gen, "a": a, "b": b, "sm": sm, "pairs": pairs, "head_pairs": head_pairs,
        "words": (len(a), len(b), matched),
        "text_recall": frac(matched, len(a)),
        "text_precision": frac(matched, len(b)),
        "text_f1": frac(2 * matched, len(a) + len(b)),
        "roles": frac(same_coarse, matched),
        "roles_exact": frac(same_exact, matched),
        "headings_found": frac(len(head_pairs), len(ref.headings)),
        "heading_level": frac(sum(r[0] == g[0] for r, g in head_pairs), len(head_pairs)),
        "heading_relative": frac(_relative_levels(head_pairs), len(head_pairs)),
        "cells_found": frac(sum((ref_cells & gen_cells).values()), sum(ref_cells.values())),
        "header_cells": frac(sum(ref_th[t] == gen_th[t] for t in common), len(common)),
        "bold": frac(sum(ref.tokens[i].bold == gen.tokens[j].bold for i, j in plain), len(plain)),
        "italic": frac(sum(ref.tokens[i].italic == gen.tokens[j].italic for i, j in plain), len(plain)),
        "links_found": frac(len(set(ref.links) & set(gen.links)), len(set(ref.links))),
    }


def pc(x) -> str:
    return "  n/a " if x is None else f"{100 * x:5.1f}%"


def print_summary(r: dict) -> None:
    ref, gen = r["ref"], r["gen"]
    na, nb, matched = r["words"]
    print(f"words          reference {na}, generated {nb}, aligned {matched}")
    print(f"text           recall {pc(r['text_recall'])}   precision {pc(r['text_precision'])}   "
          f"F1 {pc(r['text_f1'])}")
    print(f"roles          coarse {pc(r['roles'])}   exact {pc(r['roles_exact'])}")
    print(f"headings       found {len(r['head_pairs'])}/{len(ref.headings)} {pc(r['headings_found'])}   "
          f"same level {pc(r['heading_level'])}   same relative level {pc(r['heading_relative'])}   "
          f"generated {len(gen.headings)}")
    print(f"tables         reference {ref.tables}, generated {gen.tables}   cells found "
          f"{pc(r['cells_found'])}   header/data agreement {pc(r['header_cells'])}")
    print(f"inline         bold {pc(r['bold'])}   italic {pc(r['italic'])}   "
          f"links found {len(set(ref.links) & set(gen.links))}/{len(set(ref.links))}")


def print_details(r: dict) -> None:
    ref, gen, pairs, head_pairs = r["ref"], r["gen"], r["pairs"], r["head_pairs"]
    confusion = Counter((coarse(ref.tokens[i].role), coarse(gen.tokens[j].role)) for i, j in pairs)
    print("\nrole confusion (reference -> generated, aligned words):")
    for (rr, gr), n in sorted(confusion.items(), key=lambda kv: -kv[1]):
        if rr != gr:
            print(f"  {rr:8s} -> {gr:8s} {n}")
    paired_ref = {id(x) for x, _ in head_pairs}
    paired_gen = {id(y) for _, y in head_pairs}
    print("\nreference headings not produced as headings:")
    for h in ref.headings:
        if id(h) not in paired_ref:
            print(f"  h{h[0]} {h[1]}")
    print("\nheadings with a different level (reference -> generated):")
    for x, y in head_pairs:
        if x[0] != y[0]:
            print(f"  h{x[0]} -> h{y[0]}  {x[1]}")
    print("\ngenerated headings not in the reference:")
    for h in gen.headings:
        if id(h) not in paired_gen:
            print(f"  h{h[0]} {h[1]}")
    print("\nruns of aligned words with a different role (reference -> generated):")
    shown, k = 0, 0
    while k < len(pairs) and shown < 30:
        i, j = pairs[k]
        rr, gr = coarse(ref.tokens[i].role), coarse(gen.tokens[j].role)
        if rr == gr:
            k += 1
            continue
        start = k
        while (k < len(pairs) and coarse(ref.tokens[pairs[k][0]].role) == rr
               and coarse(gen.tokens[pairs[k][1]].role) == gr):
            k += 1
        if k - start >= 3:
            words = " ".join(ref.tokens[p[0]].word for p in pairs[start:k])
            print(f"  {rr} -> {gr} [{k - start}] {words[:140]}")
            shown += 1
    print("\nreference text missing from the output (runs of 4+ words):")
    _gaps(r["a"], r["sm"].get_opcodes(), side="a")
    print("\ngenerated text not in the reference (runs of 4+ words):")
    _gaps(r["b"], r["sm"].get_opcodes(), side="b")
    missing_links = sorted(set(ref.links) - set(gen.links))
    if missing_links:
        print("\nlinks missing:", *missing_links, sep="\n  ")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("generated")
    ap.add_argument("reference")
    ap.add_argument("--ignore-heading", action="append", default=[],
                    help="drop the section under this heading from both files (repeatable)")
    ap.add_argument("-v", "--verbose", action="store_true", help="list mismatches")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    result = compare(args.generated, args.reference, args.ignore_heading)
    print_summary(result)
    if args.verbose:
        print_details(result)
    return 0


def _relative_levels(head_pairs) -> int:
    """Count headings whose level step from the previous paired heading agrees
    (tolerates a constant offset such as H1 vs H2 for top sections)."""
    ok, prev = 0, None
    for (rl, _), (gl, _) in head_pairs:
        if prev is None or (rl - prev[0]) == (gl - prev[1]):
            ok += 1
        prev = (rl, gl)
    return ok


def _gaps(words, opcodes, side: str) -> None:
    shown = 0
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "equal":
            continue
        lo, hi = (i1, i2) if side == "a" else (j1, j2)
        if hi - lo >= 4:
            snippet = " ".join(words[lo:hi])
            print(f"  [{hi - lo} words] {snippet[:160]}{'...' if len(snippet) > 160 else ''}")
            shown += 1
            if shown >= 40:
                print("  ...")
                return


if __name__ == "__main__":
    sys.exit(main())
