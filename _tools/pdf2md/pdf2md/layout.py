"""Page layout: glyphs -> lines -> blocks.

This module is about geometry: which glyphs form a line, which lines form a
paragraph, what is page furniture (running headers, footers, page numbers) and
what is a table of contents.  Deciding what a block *means* (heading, list
item...) happens in semantics.py.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from statistics import median

from .reader import Glyph, StructNode

SPACE_GAP = 0.17   # em: a gap this wide is a word space even without a space glyph
SEG_GAP = 1.0      # em: a gap this wide splits a line into segments (maybe columns)
TAB_GAP = 2.5      # em: a gap this wide acts like a tab stop; never prose

BULLET_CHARS = "•●○◦▪■□▫‣⁃∙·◆◇❖➢➤►▸▶✓✔☐☑❑➔"
_MARKER = re.compile(
    r"^(?:(?P<bullet>[" + BULLET_CHARS + r"\ue000-\uf8ff])"
    r"|(?P<num>\(?\d{1,3}[.)])(?!\d)"
    r"|(?P<alpha>\(?[a-zA-Z][.)])"
    r"|(?P<roman>\(?(?:[ivxl]{1,6}|[IVXL]{1,6})[.)])"
    r"|(?P<dash>[-–—*]))"
    r"\s+(?=\S)"
)
_PAGE_NUM = re.compile(
    r"^(?:page\s+)?(?:\d{1,4}|[ivxlcdm]{1,7})(?:\s*(?:of|/)\s*\d{1,4})?$"
    r"|^[-–—]\s*\d{1,4}\s*[-–—]$",
    re.I,
)
_TOC_LEADER = re.compile(r"(?:\.\s?){4,}\s*\S{1,8}\s*$|…{2,}\s*\S{1,8}\s*$|_{4,}\s*\d+\s*$")
_TOC_TITLE = re.compile(r"^(?:table\s+of\s+)?contents$", re.I)
_NUMERIC = re.compile(r"^[(\-–$€£+]*\d[\d,.]*%?\)?[‡†*§¹²³]*$")


def is_numeric(text: str) -> bool:
    t = text.strip().replace(" ", "")
    return bool(t) and (bool(_NUMERIC.match(t)) or t in {"-", "–", "—", "N/A", "n/a", "NA"})


def glyph_text(glyphs: list[Glyph]) -> str:
    """Text of glyphs on one line, inserting word spaces where needed."""
    parts: list[str] = []
    prev: Glyph | None = None
    space = False
    for g in glyphs:
        if g.is_space:
            space = True
            continue
        if prev is not None and (space or g.x0 - prev.x1 > SPACE_GAP * min(g.size, prev.size)):
            parts.append(" ")
        parts.append(g.text)
        prev, space = g, False
    return "".join(parts)


@dataclass(eq=False)
class Line:
    page: int
    glyphs: list[Glyph]
    x0: float = 0.0
    x1: float = 0.0
    top: float = 0.0
    bottom: float = 0.0
    base: float = 0.0
    size: float = 0.0
    segments: list[list[Glyph]] = field(default_factory=list)
    max_gap: float = 0.0    # widest gap between segments, in em

    def __post_init__(self) -> None:
        self.update()

    def update(self) -> None:
        self.glyphs.sort(key=lambda g: g.x0)
        ink = self.ink
        if not ink:
            return
        self.x0 = min(g.x0 for g in ink)
        self.x1 = max(g.x1 for g in ink)
        self.top = min(g.top for g in ink)
        self.bottom = max(g.bottom for g in ink)
        normal = [g for g in ink if g.script == 0] or ink
        sizes = Counter(round(g.size, 1) for g in normal)
        self.size = sizes.most_common(1)[0][0]
        self.base = median(g.base for g in normal)
        self.segments, self.max_gap = [], 0.0
        cur: list[Glyph] = []
        prev: Glyph | None = None
        for g in self.glyphs:
            if g.is_space:
                if cur:
                    cur.append(g)
                continue
            if prev is not None:
                gap = (g.x0 - prev.x1) / max(self.size, 1.0)
                if gap > SEG_GAP:
                    self.segments.append(cur)
                    self.max_gap = max(self.max_gap, gap)
                    cur = []
            cur.append(g)
            prev = g
        if cur:
            self.segments.append(cur)

    @property
    def ink(self) -> list[Glyph]:
        return [g for g in self.glyphs if not g.is_space]

    @property
    def text(self) -> str:
        return glyph_text(self.glyphs)

    @property
    def style(self) -> str:
        ink = [g for g in self.ink if g.text.isalnum()] or self.ink
        bold = sum(g.bold for g in ink) / len(ink)
        italic = sum(g.italic for g in ink) / len(ink)
        if bold >= 0.9:
            return "bold-italic" if italic >= 0.9 else "bold"
        if italic >= 0.9:
            return "italic"
        if bold <= 0.1 and italic <= 0.1:
            return "regular"
        return "mixed"

    def first_word_width(self) -> float:
        ink = self.ink
        if not ink:
            return 0.0
        end = ink[0].x1
        for prev, g in zip(ink, ink[1:]):
            if g.x0 - prev.x1 > SPACE_GAP * g.size or any(
                    s.is_space and prev.x1 - 0.5 <= s.x0 <= g.x0 for s in self.glyphs):
                break
            end = g.x1
        return end - ink[0].x0

    def tag_block(self) -> StructNode | None:
        counts = Counter(g.node.block for g in self.ink if g.node is not None)
        return counts.most_common(1)[0][0] if counts else None


def marker_match(text: str):
    return _MARKER.match(text)


def text_start(line: Line) -> float:
    """x where a line's text starts, after any list marker."""
    m = marker_match(line.text)
    if not m:
        return line.x0
    want = m.group(0).replace(" ", "")
    for g in line.ink:
        if not want:
            return g.x0
        want = want[len(g.text):] if want.startswith(g.text) else ""
    return line.x0


def _all_caps(line: Line) -> bool:
    letters = [g.text for g in line.ink if g.text.isalpha()]
    return len(letters) >= 2 and not any(t.islower() for t in letters)


def build_lines(glyphs: list[Glyph], page: int) -> list[Line]:
    """Group glyphs into lines by baseline, attaching super/subscripts."""
    if not glyphs:
        return []
    rows: list[list[Glyph]] = []
    ref = 0.0
    for g in sorted(glyphs, key=lambda g: (g.base, g.x0)):
        if rows and abs(g.base - ref) <= 0.3 * max(g.size, 1.0):
            rows[-1].append(g)
        else:
            rows.append([g])
            ref = g.base
    lines = [Line(page, row) for row in rows]
    lines = [ln for ln in lines if ln.ink]
    return _attach_scripts(lines)


def _attach_scripts(lines: list[Line]) -> list[Line]:
    """Merge small raised/lowered rows (footnote marks, exponents) into the
    line they belong to."""
    changed = True
    while changed:
        changed = False
        for i, ln in enumerate(lines):
            for j in (i - 1, i + 1):
                if not 0 <= j < len(lines):
                    continue
                other = lines[j]
                if ln.size > 0.85 * other.size:
                    continue
                overlap = min(ln.bottom, other.bottom) - max(ln.top, other.top)
                if overlap < 0.3 * max(ln.bottom - ln.top, 1.0):
                    continue
                em = other.size
                if ln.x0 < other.x0 - em or ln.x1 > other.x1 + em:
                    continue
                script = 1 if ln.base < other.base else -1
                for g in ln.glyphs:
                    g.script = script
                other.glyphs.extend(ln.glyphs)
                other.update()
                del lines[i]
                changed = True
                break
            if changed:
                break
    return lines


# ------------------------------------------------------------- doc stats --

@dataclass
class DocStats:
    body_size: float = 12.0
    pitch: dict = field(default_factory=dict)
    left: float = 72.0
    right: float = 540.0
    acronyms: set = field(default_factory=set)

    def line_pitch(self, size: float) -> float:
        key = round(size * 2) / 2
        if key in self.pitch:
            return self.pitch[key]
        return size * 1.2


def compute_stats(pages: list[list[Line]]) -> DocStats:
    stats = DocStats()
    sizes: Counter = Counter()
    for lines in pages:
        for ln in lines:
            sizes[round(ln.size * 2) / 2] += len(ln.ink)
    if sizes:
        stats.body_size = sizes.most_common(1)[0][0]
    pitches: dict[float, Counter] = defaultdict(Counter)
    lefts: Counter = Counter()
    rights: list[float] = []
    for lines in pages:
        for a, b in zip(lines, lines[1:]):
            if abs(a.size - b.size) < 0.6 and len(a.segments) == 1 and len(b.segments) == 1:
                d = b.base - a.base
                if 0.9 * a.size <= d <= 2.0 * a.size:
                    pitches[round(a.size * 2) / 2][round(d * 2) / 2] += 1
        for ln in lines:
            if abs(ln.size - stats.body_size) < 0.6:
                lefts[round(ln.x0)] += 1
                if len(ln.text.split()) >= 6 and len(ln.segments) == 1:
                    rights.append(ln.x1)
    stats.pitch = {size: c.most_common(1)[0][0] for size, c in pitches.items()}
    if lefts:
        stats.left = lefts.most_common(1)[0][0]
    if rights:
        rights.sort()
        stats.right = rights[min(len(rights) - 1, int(len(rights) * 0.95))]
    return stats


# ----------------------------------------------------- page furniture/TOC --

def _furniture_key(text: str) -> str:
    return re.sub(r"\d+", "#", text.lower()).strip()


def remove_furniture(pages: list[list[Line]], heights: list[float]) -> int:
    """Drop running headers/footers and page numbers.  Returns lines removed."""
    n = len(pages)
    seen: dict[str, set] = defaultdict(set)

    def in_band(ln: Line, h: float) -> bool:
        return ln.bottom < 0.12 * h or ln.top > 0.88 * h

    for i, lines in enumerate(pages):
        edge = lines[:3] + lines[-3:]
        for ln in edge:
            if in_band(ln, heights[i]):
                seen[_furniture_key(ln.text)].add(i)
    repeated = {k for k, v in seen.items() if n >= 3 and len(v) >= max(3, 0.3 * n)}
    removed = 0
    for i, lines in enumerate(pages):
        keep = []
        for ln in lines:
            text = ln.text.strip()
            if in_band(ln, heights[i]) and (_furniture_key(text) in repeated or _PAGE_NUM.match(text)):
                removed += 1
                continue
            keep.append(ln)
        pages[i] = keep
    return removed


def _is_toc_line(ln: Line, use_tags: bool) -> bool:
    if _TOC_LEADER.search(ln.text.strip()):
        return True
    if use_tags:
        nodes = [g.node for g in ln.ink if g.node is not None]
        if nodes and sum(1 for n in nodes if n.ancestor("TOC", "TOCI")) > 0.6 * len(nodes):
            return True
    return False


def remove_toc(pages: list[list[Line]], use_tags: bool) -> list[int]:
    """Remove table-of-contents pages' entries.  Returns affected page indexes."""
    affected = []
    for i, lines in enumerate(pages):
        if not lines:
            continue
        flags = [_is_toc_line(ln, use_tags) for ln in lines]
        if sum(flags) < max(3, 0.4 * len(lines)):
            continue
        affected.append(i)
        keep = []
        for k, ln in enumerate(lines):
            nxt_leader_only = (k + 1 < len(lines) and flags[k + 1]
                               and not re.search(r"[A-Za-z]{2}", lines[k + 1].text.split("..")[0]))
            if flags[k] or nxt_leader_only or _TOC_TITLE.match(ln.text.strip()):
                continue
            keep.append(ln)
        pages[i] = keep
    return affected


# ------------------------------------------------------------ paragraphs --

@dataclass(eq=False)
class Block:
    lines: list[Line] = field(default_factory=list)
    kind: str = "p"                 # p, h, li, table, caption
    level: int = 0                  # heading level (h)
    table: object | None = None     # tables.Table (table)
    figure: object | None = None    # semantics.FigureBlock (figure)
    marker: str | None = None       # list marker text (li)
    marker_kind: str | None = None  # bullet / num / alpha / roman / dash
    centered: bool = False
    cover: bool = False             # on a title page: plain text, never a heading
    runin: bool = False             # a bold title split off the start of its paragraph
    tag: str | None = None          # dominant structure type, when tagged
    gap_after: float = 0.0          # vertical space before next block, in pitches

    @property
    def page(self) -> int:
        if self.lines:
            return self.lines[0].page
        return getattr(self.table or self.figure, "page", 0)

    @property
    def glyphs(self) -> list[Glyph]:
        return [g for ln in self.lines for g in ln.glyphs]

    @property
    def ink(self) -> list[Glyph]:
        return [g for ln in self.lines for g in ln.ink]

    @property
    def text(self) -> str:
        out = ""
        for ln in self.lines:
            t = ln.text.strip()
            if not out:
                out = t
            elif out.endswith("-") and len(out) > 1 and out[-2].isalpha():
                out += t
            else:
                out += " " + t
        return out

    @property
    def x0(self) -> float:
        return min(ln.x0 for ln in self.lines) if self.lines else 0.0


class Segmenter:
    """Splits a reading-order run of lines into paragraph-like blocks."""

    def __init__(self, stats: DocStats, use_tags: bool, right: float | None = None):
        self.stats = stats
        self.use_tags = use_tags
        self.right = right if right is not None else stats.right

    def split(self, lines: list[Line]) -> list[Block]:
        blocks: list[Block] = []
        cur: Block | None = None
        for ln in lines:
            if cur is None or self.breaks(cur, cur.lines[-1], ln):
                cur = Block([ln])
                blocks.append(cur)
            else:
                cur.lines.append(ln)
        for a, b in zip(blocks, blocks[1:]):
            if a.page == b.page and a.lines and b.lines:
                last, first = a.lines[-1], b.lines[0]
                a.gap_after = (first.base - last.base) / self.stats.line_pitch(last.size)
            else:
                a.gap_after = 1.0   # across a page break the spacing is unknown
        if blocks:
            blocks[-1].gap_after = 99.0
        return blocks

    def breaks(self, cur: Block, a: Line, b: Line) -> bool:
        em = max(a.size, b.size, 1.0)
        if b.page != a.page:
            return not self.continues(cur, a, b)
        # Tags: different tagged blocks always break.  Lines of one tagged
        # block can still be split by clear geometric evidence (some exports
        # put a list item and the paragraph after it in one element).
        same_tag = False
        if self.use_tags:
            na, nb = a.tag_block(), b.tag_block()
            if na is not None and nb is not None:
                if na is not nb:
                    return True
                same_tag = True
        pitch = b.base - a.base
        if pitch <= 0.3 * em:
            return True
        if pitch > (2.5 if same_tag else 1.3) * self.stats.line_pitch(a.size) + 0.5:
            return True
        if abs(a.size - b.size) > 0.6:
            return True
        sa, sb = a.style, b.style
        bold_run_wraps = sa == "bold" and sb == "mixed" and b.ink and b.ink[0].bold
        if sa != sb and ({sa, sb} & {"bold", "italic", "bold-italic"}) and not bold_run_wraps:
            return True
        if a.max_gap >= TAB_GAP or b.max_gap >= TAB_GAP:
            return True
        hyphen = a.text.rstrip().endswith("-")
        forced = not hyphen and (self.right - a.x1) > b.first_word_width() + 0.4 * em
        if forced and _all_caps(a) and _all_caps(b) and a.text.rstrip()[-1:] not in ".:;":
            forced = False   # a heading or label set in capitals, wrapped by hand
        m = marker_match(b.text)
        if m and (m.group("bullet") or forced or b.x0 < a.x0 - 0.5 * em):
            return True
        # Text never continues to the left of a list item's marker.
        if b.x0 < a.x0 - 0.8 * em and (len(cur.lines) >= 2 or marker_match(cur.lines[0].text)):
            return True
        if same_tag:
            return False
        if forced:
            return True
        if b.x0 > a.x0 + 0.8 * em and a.text.rstrip()[-1:] in ".!?:":
            return True
        return False

    def continues(self, cur: Block, a: Line, b: Line) -> bool:
        """Does line b, first on a new page, continue the block ending at a?"""
        if self.use_tags:
            na, nb = a.tag_block(), b.tag_block()
            if na is not None and na is nb:
                return True
        if marker_match(b.text):
            return False
        if abs(a.size - b.size) > 0.6 or a.style != b.style:
            return False
        # The continuation must start where the block's text runs: at the
        # hanging indent of a list item, at the left edge of a paragraph.
        if len(cur.lines) > 1:
            left = cur.lines[1].x0
        else:
            left = text_start(cur.lines[0])
        if abs(b.x0 - left) > 0.8 * max(a.size, b.size):
            return False
        if a.max_gap >= TAB_GAP or b.max_gap >= TAB_GAP:
            return False
        if abs(a.size - self.stats.body_size) > 0.6:
            return False
        tail = a.text.rstrip()
        head = b.text.lstrip()
        if not tail or not head:
            return False
        if tail[-1] in ".!?":
            return head[0].islower()
        if tail[-1] == ":":
            return False
        return True
