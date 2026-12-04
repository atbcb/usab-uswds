"""Semantics: decide what each block is and build the output document.

Input is a reading-order list of layout Blocks (paragraph-sized runs of lines
plus tables).  Output is a small document model - headings with levels,
paragraphs with styled runs, nested lists and tables - that the renderers
turn into Markdown or HTML.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from .layout import TAB_GAP, Block, DocStats, Line, is_numeric, marker_match


# ------------------------------------------------------------------ model --

@dataclass
class Run:
    text: str
    bold: bool = False
    italic: bool = False
    link: str | None = None
    script: int = 0

    def same_style(self, other: "Run") -> bool:
        return (self.bold, self.italic, self.link, self.script) == (
            other.bold, other.italic, other.link, other.script)


def runs_text(runs: list[Run]) -> str:
    return "".join(r.text for r in runs)


@dataclass
class Heading:
    level: int
    runs: list[Run]
    runin: bool = False      # body text follows on the very next line
    italic: bool = False     # set in italics in the PDF (a minor "run-in" heading)

    @property
    def text(self) -> str:
        return runs_text(self.runs).strip()


@dataclass
class Paragraph:
    lines: list[list[Run]]          # >1 entry only where line breaks matter

    @property
    def text(self) -> str:
        return " ".join(runs_text(r).strip() for r in self.lines)


@dataclass
class ListItem:
    content: list = field(default_factory=list)   # Paragraph | ListBlock


@dataclass
class ListBlock:
    ordered: bool
    start: int = 1
    style: str = "1"                 # 1, a, A, i, I for ordered lists
    items: list[ListItem] = field(default_factory=list)


@dataclass
class TableCell:
    content: list = field(default_factory=list)   # Paragraph | ListBlock
    header: bool = False
    scope: str | None = None
    rowspan: int = 1
    colspan: int = 1
    numeric: bool = False


@dataclass
class TableBlock:
    rows: list[list[TableCell | None]]
    header_rows: int = 0
    caption: list[Run] | None = None


@dataclass(eq=False)
class FigureBlock:
    page: int
    bbox: tuple[float, float, float, float]   # x0, top, x1, bottom on the page
    alt: str = ""
    caption: list[Run] | None = None
    src: str | None = None                    # image path, once saved

    @property
    def top(self) -> float:
        return self.bbox[1]


@dataclass
class Document:
    title: str
    lang: str | None
    blocks: list
    source: str = ""
    notes: list[str] = field(default_factory=list)

    def figures(self) -> list[FigureBlock]:
        return [b for b in self.blocks if isinstance(b, FigureBlock)]


# ------------------------------------------------------------------- runs --

def lines_to_runs(lines: list[Line], plain: bool = False) -> list[Run]:
    """Styled runs for a block's lines, joining lines with spaces and keeping
    hyphenated line ends together."""
    runs: list[Run] = []

    def add(text: str, bold: bool, italic: bool, link: str | None, script: int) -> None:
        if plain:
            bold = italic = False
        if runs and (runs[-1].bold, runs[-1].italic, runs[-1].link, runs[-1].script) == (bold, italic, link, script):
            runs[-1].text += text
        else:
            runs.append(Run(text, bold, italic, link, script))

    for li, ln in enumerate(lines):
        if li > 0 and runs:
            tail = runs_text(runs).rstrip(" ")
            if tail.endswith("\u00ad"):
                _trim(runs, 1 + len(runs_text(runs)) - len(tail))
            elif not (tail.endswith("-") and len(tail) > 1 and tail[-2].isalpha()):
                runs[-1].text = runs[-1].text.rstrip(" ") + " "
            else:
                runs[-1].text = runs[-1].text.rstrip(" ")
        prev = None
        space = False
        for g in ln.glyphs:
            if g.is_space:
                space = True
                continue
            if prev is not None and (space or g.x0 - prev.x1 > 0.17 * min(g.size, prev.size)):
                add(" ", prev.bold and g.bold, prev.italic and g.italic,
                    prev.link if prev.link == g.link else None, 0)
            add(g.text, g.bold, g.italic, g.link, g.script)
            prev, space = g, False
    for r in runs:
        r.text = r.text.replace("\u00ad", "")
    return [r for r in runs if r.text]


def _trim(runs: list[Run], n: int) -> None:
    while n > 0 and runs:
        cut = min(n, len(runs[-1].text))
        runs[-1].text = runs[-1].text[:-cut]
        n -= cut
        if not runs[-1].text:
            runs.pop()


def strip_prefix(runs: list[Run], prefix: str) -> list[Run]:
    """Remove a leading marker (e.g. '•' or '3.') and the space after it."""
    want = prefix.replace(" ", "")
    out = [Run(r.text, r.bold, r.italic, r.link, r.script) for r in runs]
    for r in out:
        k = 0
        while k < len(r.text) and want:
            if r.text[k].isspace():
                k += 1
            elif r.text[k] == want[0]:
                want = want[1:]
                k += 1
            else:
                return strip_runs(runs)    # marker not where expected; leave text alone
        r.text = r.text[k:]
        if not want:
            break
    return strip_runs([r for r in out if r.text])


def strip_runs(runs: list[Run]) -> list[Run]:
    runs = [Run(r.text, r.bold, r.italic, r.link, r.script) for r in runs]
    while runs and not runs[0].text.strip():
        runs.pop(0)
    while runs and not runs[-1].text.strip():
        runs.pop()
    if runs:
        runs[0].text = runs[0].text.lstrip()
        runs[-1].text = runs[-1].text.rstrip()
    return runs


# -------------------------------------------------------------- features --

_SMALL_WORDS = {
    "a", "an", "and", "as", "at", "but", "by", "for", "from", "in", "into",
    "nor", "of", "on", "onto", "or", "over", "per", "the", "to", "up", "via",
    "vs", "with", "within", "without",
}
_CAPTION = re.compile(r"^(table|figure|exhibit|chart|graph)\s+[\dA-Z]+(\.\d+)?\s*[.:–—-]", re.I)
_HEADING_TAGS = {"H", "H1", "H2", "H3", "H4", "H5", "H6", "Title"}
_CONTAINER = re.compile(r"^(appendix|annex|attachment|part|chapter|volume|book)\s+([A-Z]|[0-9]+|[IVXL]+)\b", re.I)


@dataclass
class Features:
    words: int
    bold: float       # share of letters/digits set in bold
    italic: float
    max_size: float   # largest font size covering a real share of the text
    caps: bool        # all letters are capitals (incl. small caps)
    last: str         # last character


def features(block: Block, stats: DocStats) -> Features:
    ink = block.ink
    letters = [g for g in ink if g.text.isalpha()]
    alnum = [g for g in ink if g.text.isalnum()] or ink
    n = max(len(alnum), 1)
    sizes = Counter(round(g.size, 1) for g in ink if g.script == 0)
    common = sizes.most_common(1)[0][0] if sizes else stats.body_size
    big = max((s for s, c in sizes.items() if c >= 0.05 * len(ink) or c >= 2), default=common)
    text = block.text
    return Features(
        words=len(text.split()),
        bold=sum(g.bold for g in alnum) / n,
        italic=sum(g.italic for g in alnum) / n,
        max_size=big,
        caps=len(letters) >= 2 and not any(g.text.islower() for g in letters),
        last=text.rstrip()[-1:],
    )


def signature(f: Features, runin: bool = False) -> tuple[int, int, int, int, int]:
    """A heading's visual style, ordered so that bigger means more prominent.
    A title run into its paragraph ranks below the same font on its own line."""
    return (round(f.max_size), int(f.caps), int(f.bold >= 0.9), int(f.italic >= 0.9), int(not runin))


def fix_small_caps(block: Block) -> None:
    """Small caps come out as capitals in two sizes; restore the lower case."""
    for ln in block.lines:
        letters = [g for g in ln.ink if g.text.isalpha()]
        if not letters or any(g.text.islower() for g in letters):
            continue
        big = max(g.size for g in letters)
        if len({round(g.size, 1) for g in letters}) < 2:
            continue
        for g in letters:
            if g.size < 0.9 * big:
                g.text = g.text.lower()


def title_case(text: str, acronyms: set[str]) -> str:
    words = text.split(" ")
    out = []
    for i, w in enumerate(words):
        core = w.strip("()[]{}\"'“”‘’.,:;!?")
        if not any(ch.isalpha() for ch in core) or core in acronyms:
            out.append(w)
            continue
        low = w.lower()
        if 0 < i < len(words) - 1 and core.lower() in _SMALL_WORDS:
            out.append(low)
            continue
        parts = re.split(r"([-/])", low)
        out.append("".join(p if p in "-/" else _cap(p, acronyms) for p in parts))
    return " ".join(out)


def _cap(word: str, acronyms: set[str]) -> str:
    core = word.strip("()[]{}\"'“”‘’.,:;!?")
    if core.upper() in acronyms:
        return word.replace(core, core.upper())
    for k, ch in enumerate(word):
        if ch.isalpha():
            return word[:k] + ch.upper() + word[k + 1:]
    return word


def collect_acronyms(blocks: list[Block]) -> set[str]:
    """Words written in capitals inside ordinary sentences more often than
    capitalized ("ACT" for a task force vs. "Act" for a law)."""
    upper: Counter = Counter()
    capitalized: Counter = Counter()
    for b in blocks:
        if b.kind == "table":
            continue
        text = b.text
        letters = [c for c in text if c.isalpha()]
        if len(letters) < 20 or sum(c.isupper() for c in letters) > 0.5 * len(letters):
            continue
        for w in re.findall(r"[A-Za-z][A-Za-z0-9&.]*[A-Za-z0-9]", text):
            core = w.rstrip(".")
            if len(core) < 2:
                continue
            if core.isupper():
                upper[core] += 1
            elif core[0].isupper() and core[1:].islower():
                capitalized[core.upper()] += 1
    return {w for w, n in upper.items() if n > capitalized[w]}


# ------------------------------------------------------------ classifier --

@dataclass
class Options:
    use_tags: bool = True
    title_case_caps: bool = True
    linearize_layout_tables: bool = True
    title_heading: bool = True   # the document title is emitted as the only H1
    runin_headings: bool = True  # "**Title.** Body text..." paragraphs become heading + text


class Classifier:
    def __init__(self, stats: DocStats, options: Options):
        self.stats = stats
        self.opt = options

    # -- run-in headings -------------------------------------------------
    def split_runins(self, blocks: list[Block]) -> list[Block]:
        """Split "**Public Rights-of-Way.** When the Board..." into a heading
        block and a paragraph block."""
        if not self.opt.runin_headings:
            return blocks
        out: list[Block] = []
        for b in blocks:
            parts = self._split_runin(b) if b.kind == "p" and b.lines and not b.cover else None
            out.extend(parts or [b])
        return out

    def _split_runin(self, b: Block) -> list[Block] | None:
        if marker_match(b.lines[0].text):
            return None
        ink = b.ink
        j = 0
        while j < len(ink) and ink[j].bold:
            j += 1
        if j == 0 or j == len(ink):
            return None
        k = j
        while k < len(ink) and ink[k].text in ".–—":
            k += 1
        lead = " ".join(_glyph_words(ink[:j]))
        words = lead.split()
        long_words = [w for w in words if sum(c.isalpha() for c in w) >= 4]
        capitalized = [w for w in long_words if w.lstrip("(“\"'")[:1].isupper()]
        # A title ends with a period (bold or not); "Label:" lead-ins stay inline.
        punctuated = k > j or lead.rstrip()[-1:] == "."
        rest_words = len(_glyph_words(ink[k:]))
        if (not 2 <= len(words) <= 15 or not punctuated or rest_words < 8
                or not long_words or len(capitalized) < 0.6 * len(long_words)):
            return None
        head_ids = {id(g) for g in ink[:j]}
        body_ids = {id(g) for g in ink[k:]}
        head_lines, body_lines = [], []
        for ln in b.lines:
            hg = [g for g in ln.glyphs if id(g) in head_ids or (g.is_space and _between(g, ln, head_ids))]
            bg = [g for g in ln.glyphs if id(g) in body_ids or (g.is_space and _between(g, ln, body_ids))]
            if any(not g.is_space for g in hg):
                head_lines.append(Line(ln.page, hg))
            if any(not g.is_space for g in bg):
                body_lines.append(Line(ln.page, bg))
        head = Block(head_lines, tag=b.tag, gap_after=0.0, runin=True)
        body = Block(body_lines, tag=b.tag, gap_after=b.gap_after)
        return [head, body]

    # -- blocks -> kinds ------------------------------------------------
    def classify(self, blocks: list[Block]) -> None:
        for b in blocks:
            if b.kind == "table" or not b.lines:
                continue
            if self.opt.use_tags:
                counts = Counter(g.node.block.type for g in b.ink if g.node is not None)
                if counts:
                    b.tag = counts.most_common(1)[0][0]
                # Marked-content tags sometimes keep the heading role that the
                # structure tree lost (Word: BDC /H1 inside a /P element).
                mtags = Counter(g.mtag for g in b.ink if g.mtag)
                if mtags and b.tag not in _HEADING_TAGS:
                    top, n = mtags.most_common(1)[0]
                    if top in _HEADING_TAGS and n >= 0.8 * len(b.ink):
                        b.tag = top
            m = marker_match(b.text)
            if m:
                b.marker = m.group(0).strip()
                b.marker_kind = next(k for k in ("bullet", "num", "alpha", "roman", "dash") if m.group(k))
        # Walk backwards so each block can see what the block after it became.
        for i in range(len(blocks) - 1, -1, -1):
            b = blocks[i]
            if b.kind in ("table", "figure") or not b.lines:
                continue
            if b.cover:
                b.kind = "p"
                continue
            nxt = blocks[i + 1] if i + 1 < len(blocks) else None
            f = features(b, self.stats)
            if b.marker_kind == "bullet" or (b.tag in ("LBody", "LI") and b.marker_kind):
                b.kind = "li"
            elif _CAPTION.match(b.text) and self._near_table(blocks, i):
                b.kind = "caption"
            elif self._is_heading(b, f, nxt):
                b.kind = "h"
            elif b.marker_kind:
                b.kind = "li"
            else:
                b.kind = "p"
        self._validate_lists(blocks)

    def _near_table(self, blocks, i) -> bool:
        """Is block i right before or after a table or figure?"""
        for j in (i - 1, i + 1):
            if 0 <= j < len(blocks) and blocks[j].kind in ("table", "figure"):
                return True
        return False

    def _is_heading(self, b: Block, f: Features, nxt: Block | None) -> bool:
        if f.words == 0 or f.words > 30 or len(b.lines) > 3:
            return False
        text = b.text.strip()
        if f.last in (",", ";") or is_numeric(text) or not any(c.isalpha() for c in text):
            return False
        if any(ln.max_gap >= TAB_GAP for ln in b.lines):
            return False
        body = self.stats.body_size
        if b.tag in _HEADING_TAGS and f.words <= 25:
            return True
        if f.max_size >= body * 1.12 and f.words <= 20:
            return True
        next_plain = (nxt is not None and nxt.kind not in ("table", "figure") and nxt.lines
                      and features(nxt, self.stats).bold < 0.9)
        # A bold line followed by a heading in a different style is a heading
        # too (e.g. "COMPLETED RULEMAKINGS" right above "Play Areas.").
        next_head = (nxt is not None and nxt.kind == "h"
                     and (signature(features(nxt, self.stats), nxt.runin) != signature(f, b.runin)
                          or bool(_CONTAINER.match(text))))
        next_any = nxt is None or nxt.kind == "table" or next_plain or next_head
        if f.bold >= 0.9 and f.words <= 20 and f.last != ":" and next_any:
            return True
        if (f.italic >= 0.9 and f.bold < 0.5 and f.words <= 15 and f.last not in ".:"
                and next_plain and b.gap_after <= 1.3):
            return True
        has_word = any(sum(c.isalpha() for c in w) >= 3 for w in text.split())
        if f.caps and has_word and f.words <= 8 and next_plain and f.last not in ".:":
            return True
        return False

    def _validate_lists(self, blocks: list[Block]) -> None:
        """Lone 'a.' / '-' style markers are usually not lists."""
        items = [i for i, b in enumerate(blocks) if b.kind == "li"]
        for i in items:
            b = blocks[i]
            if b.marker_kind in ("bullet", "num") or b.tag in ("LBody", "LI"):
                continue
            neighbours = [blocks[j] for j in (i - 1, i + 1) if 0 <= j < len(blocks)]
            if not any(n.kind == "li" and n.marker_kind == b.marker_kind for n in neighbours):
                b.kind, b.marker, b.marker_kind = "p", None, None

    # -- headings -------------------------------------------------------
    def assign_levels(self, blocks: list[Block], top: int) -> None:
        """Rank heading styles by prominence (size, then capitals, then bold,
        then italic) and nest them, never skipping a level."""
        heads = [b for b in blocks if b.kind == "h"]
        sigs = {id(b): signature(features(b, self.stats), b.runin) for b in heads}
        ranks = {s: r for r, s in enumerate(sorted(set(sigs.values()), reverse=True))}
        stack: list[float] = []
        for b in heads:
            rank: float = ranks[sigs[id(b)]]
            if _CONTAINER.match(b.text):
                # "Appendix E" outranks the same-styled sections that follow it.
                rank -= 0.5
            while stack and stack[-1] >= rank:
                stack.pop()
            stack.append(rank)
            b.level = min(6, top + len(stack) - 1)

    # -- output model ---------------------------------------------------
    def heading_runs(self, b: Block) -> list[Run]:
        fix_small_caps(b)
        runs = strip_runs(lines_to_runs(b.lines, plain=True))
        text = runs_text(runs)
        letters = [c for c in text if c.isalpha()]
        if self.opt.title_case_caps and letters and all(c.isupper() for c in letters):
            fixed = title_case(text, self.stats.acronyms)
            runs = [Run(fixed, link=runs[0].link)] if len({r.link for r in runs}) == 1 else runs
        if runs and runs[-1].text.endswith(".") and not re.search(r"\.\S*\.$", runs[-1].text.split(" ")[-1]):
            runs[-1].text = runs[-1].text[:-1]
        return runs

    def paragraph(self, b: Block) -> Paragraph:
        if b.centered and len(b.lines) > 1:
            return Paragraph([strip_runs(lines_to_runs([ln])) for ln in b.lines])
        runs = strip_runs(lines_to_runs(b.lines))
        if b.kind == "li" and b.marker:
            runs = strip_prefix(runs, b.marker)
        return Paragraph([runs])

    def build(self, blocks: list[Block], table_builder) -> list:
        out: list = []
        stack: list[tuple[ListBlock, float, float]] = []   # list, marker x, text x
        pending_caption: list[Run] | None = None
        for i, b in enumerate(blocks):
            if b.kind in ("table", "figure"):
                stack = []
                item = table_builder(b.table) if b.kind == "table" else b.figure
                if pending_caption:
                    item.caption, pending_caption = pending_caption, None
                elif i + 1 < len(blocks) and blocks[i + 1].kind == "caption":
                    item.caption = strip_runs(lines_to_runs(blocks[i + 1].lines))
                    blocks[i + 1].kind = "consumed"
                out.append(item)
                continue
            if b.kind == "consumed":
                continue
            if b.kind == "caption":
                if i + 1 < len(blocks) and blocks[i + 1].kind in ("table", "figure"):
                    pending_caption = strip_runs(lines_to_runs(b.lines))
                    continue
                b.kind = "p"
            if b.kind == "h":
                stack = []
                nxt = blocks[i + 1] if i + 1 < len(blocks) else None
                runin = nxt is not None and nxt.kind == "p" and b.gap_after <= 1.3
                f = features(b, self.stats)
                out.append(Heading(b.level, self.heading_runs(b), runin=runin,
                                   italic=f.italic >= 0.9 and f.bold < 0.5))
                continue
            if b.kind == "li":
                ln = b.lines[0]
                mx, tx, em = ln.x0, self._text_x(ln, b.marker), ln.size
                ordered = b.marker_kind in ("num", "alpha", "roman")
                while stack and mx < stack[-1][1] - 0.75 * em:
                    stack.pop()
                # A sub-item's marker starts at or past its parent's text;
                # anything between marker and text is the same level, just
                # inconsistently indented.
                nested = bool(stack) and mx >= stack[-1][2] - 2 and mx > stack[-1][1] + 0.75 * em
                if stack and not nested and stack[-1][0].ordered == ordered:
                    lst = stack[-1][0]
                else:
                    if stack and not nested:
                        stack.pop()
                    lst = ListBlock(ordered=ordered, start=_marker_value(b.marker) if ordered else 1,
                                    style=_marker_style(b.marker, b.marker_kind))
                    if stack:
                        stack[-1][0].items[-1].content.append(lst)
                    else:
                        out.append(lst)
                    stack.append((lst, mx, tx))
                lst.items.append(ListItem([self.paragraph(b)]))
                continue
            # paragraph: continuation of a list item when indented to its text
            if stack and b.lines and b.lines[0].x0 > self.stats.left + 0.5 * b.lines[0].size:
                x = b.lines[0].x0
                for depth in range(len(stack) - 1, -1, -1):
                    if abs(x - stack[depth][2]) <= 4:
                        del stack[depth + 1:]
                        stack[depth][0].items[-1].content.append(self.paragraph(b))
                        break
                else:
                    stack = []
                    out.append(self.paragraph(b))
                continue
            stack = []
            out.append(self.paragraph(b))
        return out

    @staticmethod
    def _text_x(line: Line, marker: str | None) -> float:
        want = (marker or "").replace(" ", "")
        ink = line.ink
        k = 0
        while want and k < len(ink) and want.startswith(ink[k].text):
            want = want[len(ink[k].text):]
            k += 1
        return ink[k].x0 if k < len(ink) else line.x0


def _glyph_words(glyphs) -> list[str]:
    """Words in a reading-order glyph run (gaps of a space or more split words)."""
    words, cur, prev = [], "", None
    for g in glyphs:
        if prev is not None and (g.x0 - prev.x1 > 0.17 * g.size or g.top > prev.bottom):
            words.append(cur)
            cur = ""
        cur += g.text
        prev = g
    if cur:
        words.append(cur)
    return [w for w in words if w.strip()]


def _between(space, line: Line, ids: set[int]) -> bool:
    """Is a space glyph inside the stretch of `line` made of glyphs in ids?"""
    inside = [g for g in line.glyphs if id(g) in ids]
    return bool(inside) and inside[0].x0 <= space.x0 <= inside[-1].x1


def _marker_value(marker: str | None) -> int:
    core = (marker or "").strip("().")
    if core.isdigit():
        return int(core)
    if len(core) == 1 and core.isalpha():
        return ord(core.lower()) - ord("a") + 1
    roman = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}
    total, prev = 0, 0
    for ch in reversed(core.lower()):
        v = roman.get(ch, 0)
        total += -v if v < prev else v
        prev = max(prev, v)
    return max(total, 1)


def _marker_style(marker: str | None, kind: str | None) -> str:
    core = (marker or "").strip("().")
    if kind == "alpha":
        return "A" if core.isupper() else "a"
    if kind == "roman":
        return "I" if core.isupper() else "i"
    return "1"
