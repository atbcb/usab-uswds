"""Table detection.

Three sources, tried in this order:

1. Tags     - a tagged PDF says exactly which text belongs to which TH/TD.
2. Rules    - ruling lines drawn around cells (pdfplumber's lattice finder).
3. Spacing  - no lines at all; columns are found from consistent horizontal
              gaps between text runs across several consecutive lines.

Whatever the source, the result is a Table: a rectangular grid of Cells (or
None where a spanning cell covers the slot) with header cells marked.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from .layout import Line, build_lines, glyph_text, is_numeric, marker_match
from .reader import Glyph, PageData, StructNode


@dataclass(eq=False)
class Cell:
    glyphs: list[Glyph] = field(default_factory=list)
    header: bool = False
    scope: str | None = None        # "col" / "row" for header cells
    rowspan: int = 1
    colspan: int = 1
    bbox: tuple | None = None
    blocks: list = field(default_factory=list)   # filled in by semantics

    @property
    def text(self) -> str:
        lines = build_lines(list(self.glyphs), 0)
        return " ".join(ln.text.strip() for ln in lines)


@dataclass(eq=False)
class Table:
    rows: list[list[Cell | None]]
    page: int
    top: float
    source: str
    bbox: tuple = (0.0, 0.0, 0.0, 0.0)
    caption: str | None = None
    header_rows: int = 0

    @property
    def ncols(self) -> int:
        return max((len(r) for r in self.rows), default=0)

    def cells(self):
        for r in self.rows:
            for c in r:
                if c is not None:
                    yield c


class _Empty:
    """Placeholder for a grid slot no cell has claimed yet."""


_EMPTY = _Empty()


def _normalize(grid) -> list[list[Cell | None]]:
    rows = [[Cell() if c is _EMPTY else c for c in row] for row in grid]
    # Drop rows and columns with no text at all (Word's spacer rows/cells).
    def has_text(c):
        return c is not None and any(not g.is_space for g in c.glyphs)
    rows = [r for r in rows if any(has_text(c) for c in r)]
    if not rows:
        return rows
    width = max(len(r) for r in rows)
    keep = [j for j in range(width)
            if any(j < len(r) and (has_text(r[j]) or (r[j] is None and _covers(rows, i, j)))
                   for i, r in enumerate(rows))]
    return [[r[j] if j < len(r) else Cell() for j in keep] for r in rows]


def _covers(rows, i, j) -> bool:
    """Is the None at rows[i][j] covered by a spanning cell with text?"""
    for jj in range(j, -1, -1):
        c = rows[i][jj]
        if c is not None:
            return jj + c.colspan > j and any(not g.is_space for g in c.glyphs)
    return False


def _valid(rows, min_rows: int = 2) -> bool:
    if len(rows) < min_rows:
        return False
    filled_cols = set()
    for r in rows:
        for j, c in enumerate(r):
            if c is not None and c.glyphs:
                filled_cols.add(j)
    return len(filled_cols) >= 2


# ------------------------------------------------------------------ tags --

_PAGE_STRIDE = 10000.0   # puts every page's y range on one continuous axis


def tagged_tables(pages: list[PageData]) -> tuple[list[Table], set[int]]:
    """Build tables from TH/TD tags.  Returns tables and consumed glyph ids.

    Tags decide which text belongs to which cell, but not where the cell sits:
    Word's exports often list merged cells in odd rows, so cells are placed on
    the grid by their position on the page.  Tables whose tagged cells overlap
    each other on the page are rejected (their glyphs fall back to the ruled
    or whitespace detectors).
    """
    by_table: dict[StructNode, list[tuple[int, Glyph]]] = defaultdict(list)
    for p in pages:
        for g in p.glyphs:
            if g.node is None:
                continue
            cell = g.node.ancestor("TD", "TH")
            table = cell.ancestor("Table") if cell is not None else None
            if table is not None:
                by_table[table].append((p.index, g))
    tables, used = [], set()
    for node, items in by_table.items():
        page_of = {id(g): pi for pi, g in items}
        glyphs_by_cell: dict[StructNode, list[Glyph]] = defaultdict(list)
        for _, g in items:
            glyphs_by_cell[g.node.ancestor("TD", "TH")].append(g)
        cells: list[Cell] = []
        for cn, glyphs in glyphs_by_cell.items():
            if not any(not g.is_space for g in glyphs):
                continue
            scope = str(cn.attrs.get("Scope", "")).lower()
            cells.append(Cell(glyphs=glyphs, header=cn.type == "TH",
                              scope={"column": "col", "row": "row", "both": "col"}.get(scope)))
        if not _coherent(cells, page_of):
            continue
        grid = _normalize(_geometric_grid(cells, page_of))
        if not _valid(grid):
            continue
        first_page = min(pi for pi, _ in items)
        ink = [g for pi, g in items if pi == first_page and not g.is_space]
        if not ink:
            continue
        top = min(g.top for g in ink)
        table = Table(grid, first_page, top, "tags",
                      (min(g.x0 for g in ink), top, max(g.x1 for g in ink), max(g.bottom for g in ink)))
        mark_headers(table, trust_tags=True)
        tables.append(table)
        used.update(id(g) for _, g in items)
    return tables, used


def _box(cell: Cell, page_of: dict[int, int]) -> tuple[float, float, float, float]:
    ink = [g for g in cell.glyphs if not g.is_space]
    ys = [g.top + _PAGE_STRIDE * page_of.get(id(g), 0) for g in ink]
    ye = [g.bottom + _PAGE_STRIDE * page_of.get(id(g), 0) for g in ink]
    return min(g.x0 for g in ink), min(ys), max(g.x1 for g in ink), max(ye)


def _coherent(cells: list[Cell], page_of: dict[int, int]) -> bool:
    """False when the tags group text that does not belong together: tagged
    cells that overlap each other on the page, or a cell that jumps between
    pages anywhere other than a row breaking at the page boundary."""
    boxes = []
    per_cell: dict[int, dict[int, tuple]] = defaultdict(dict)
    for c in cells:
        per_page: dict[int, list[Glyph]] = defaultdict(list)
        for g in c.glyphs:
            if not g.is_space:
                per_page[page_of.get(id(g), 0)].append(g)
        for pi, gl in per_page.items():
            box = (id(c), pi, min(g.x0 for g in gl) + 1, min(g.top for g in gl) + 1,
                   max(g.x1 for g in gl) - 1, max(g.bottom for g in gl) - 1)
            boxes.append(box)
            per_cell[id(c)][pi] = box
    extent: dict[int, list[float]] = {}
    for _, pi, _, top, _, bottom in boxes:
        e = extent.setdefault(pi, [top, bottom])
        e[0], e[1] = min(e[0], top), max(e[1], bottom)
    for pages_of_cell in per_cell.values():
        order = sorted(pages_of_cell)
        for pa, pb in zip(order, order[1:]):
            a, b = pages_of_cell[pa], pages_of_cell[pb]
            if (pb != pa + 1 or a[5] < extent[pa][1] - 20 or b[3] > extent[pb][0] + 20
                    or min(a[4], b[4]) <= max(a[2], b[2])):
                return False
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            if a[0] == b[0] or a[1] != b[1]:
                continue
            w = min(a[4], b[4]) - max(a[2], b[2])
            h = min(a[5], b[5]) - max(a[3], b[3])
            if w > 0 and h > 0:
                small = min((a[4] - a[2]) * (a[5] - a[3]), (b[4] - b[2]) * (b[5] - b[3]))
                if w * h > 0.2 * max(small, 1.0):
                    return False
    return True


def _bands(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Group 1-D intervals into bands.  The narrowest intervals define the
    bands; a wider interval only starts a band when it overlaps none (it is
    otherwise a multi-line or spanning cell)."""
    bands: list[tuple[float, float]] = []
    for lo, hi in sorted(intervals, key=lambda iv: iv[1] - iv[0]):
        if not any(lo < b1 - 0.5 and hi > b0 + 0.5 for b0, b1 in bands):
            bands.append((lo, hi))
    return sorted(bands)


def _covered(bands: list[tuple[float, float]], lo: float, hi: float) -> list[int]:
    hits = [k for k, (b0, b1) in enumerate(bands) if lo < b1 - 0.5 and hi > b0 + 0.5]
    if hits:
        return hits
    centre = (lo + hi) / 2
    return [min(range(len(bands)), key=lambda k: abs((bands[k][0] + bands[k][1]) / 2 - centre))]


def _geometric_grid(cells: list[Cell], page_of: dict[int, int]) -> list[list]:
    boxes = [(c, _box(c, page_of)) for c in cells]
    cols = _bands([(b[0], b[2]) for _, b in boxes])
    rows = _bands([(b[1], b[3]) for _, b in boxes])
    grid: list[list] = [[_EMPTY] * len(cols) for _ in rows]
    for c, b in sorted(boxes, key=lambda cb: (cb[1][1], cb[1][0])):
        rs, cs = _covered(rows, b[1], b[3]), _covered(cols, b[0], b[2])
        r0, c0 = rs[0], cs[0]
        anchor = grid[r0][c0]
        if isinstance(anchor, Cell):          # two tagged cells in one slot: merge them
            anchor.glyphs = anchor.glyphs + c.glyphs
            continue
        c.rowspan, c.colspan = len(rs), len(cs)
        for r in rs:
            for k in cs:
                if grid[r][k] is _EMPTY:
                    grid[r][k] = None
        grid[r0][c0] = c
    return grid


# ----------------------------------------------------------------- rules --

def _snap(values: list[float], tol: float = 2.0) -> list[float]:
    out: list[float] = []
    for v in sorted(values):
        if not out or v - out[-1] > tol:
            out.append(v)
    return out


def _index(snapped: list[float], v: float) -> int:
    return min(range(len(snapped)), key=lambda i: abs(snapped[i] - v))


def ruled_tables(page: PageData, glyphs: list[Glyph]) -> tuple[list[Table], set[int]]:
    tables, used = [], set()
    for grid in page.grids:
        xs = _snap([b[0] for b in grid] + [b[2] for b in grid])
        ys = _snap([b[1] for b in grid] + [b[3] for b in grid])
        if len(xs) < 3 or len(ys) < 3:
            continue
        placed: dict[tuple[int, int], Cell] = {}
        for bbox in grid:
            x0, top, x1, bottom = bbox
            r0, r1 = _index(ys, top), _index(ys, bottom)
            c0, c1 = _index(xs, x0), _index(xs, x1)
            if r1 <= r0 or c1 <= c0:
                continue
            inside = [g for g in glyphs if id(g) not in used
                      and x0 - 1 <= g.cx <= x1 + 1 and top - 1 <= g.cy <= bottom + 1]
            used.update(id(g) for g in inside)
            placed[(r0, c0)] = Cell(glyphs=inside, rowspan=r1 - r0, colspan=c1 - c0, bbox=bbox)
        nrows, ncols = len(ys) - 1, len(xs) - 1
        rows: list[list[Cell | None]] = [[_EMPTY] * ncols for _ in range(nrows)]
        for (r, c), cell in placed.items():
            for dr in range(cell.rowspan):
                for dc in range(cell.colspan):
                    if r + dr < nrows and c + dc < ncols:
                        rows[r + dr][c + dc] = cell if (dr, dc) == (0, 0) else None
        cell_glyphs = [g for c in placed.values() for g in c.glyphs]
        grid_rows = _normalize(rows)
        # One ruled row of side-by-side boxes is still worth keeping: it is a
        # layout table, and its cells' text must not be read across columns.
        if not _valid(grid_rows, min_rows=1) or not cell_glyphs:
            used.difference_update(id(g) for g in cell_glyphs)
            continue
        top = min(g.top for g in cell_glyphs)
        table = Table(grid_rows, page.index, top, "rules",
                      (xs[0], ys[0], xs[-1], ys[-1]))
        mark_headers(table)
        tables.append(table)
    return tables, used


# --------------------------------------------------------------- spacing --

def _segments(ln: Line) -> list[list[Glyph]]:
    segs = list(ln.segments)
    # A list marker alone in the first segment belongs with the text after it.
    if len(segs) >= 2 and marker_match(glyph_text(segs[0]).strip() + " x"):
        segs = [segs[0] + segs[1]] + segs[2:]
    return segs


def _span(seg: list[Glyph]) -> tuple[float, float]:
    ink = [g for g in seg if not g.is_space] or seg
    return min(g.x0 for g in ink), max(g.x1 for g in ink)


def whitespace_tables(lines: list[Line], pitch) -> list[tuple[int, int, Table]]:
    """Find borderless tables in a page's lines.

    Returns (start, end, table) with lines[start:end] consumed by the table.
    `pitch(size)` gives the normal line spacing for a font size.
    """
    segs = [_segments(ln) for ln in lines]
    multi = [len(s) >= 2 for s in segs]
    found = []
    i = 0
    while i < len(lines):
        if not multi[i]:
            i += 1
            continue
        j = i + 1
        while j < len(lines):
            prev, ln = lines[j - 1], lines[j]
            if ln.top - prev.bottom > 2.5 * pitch(prev.size):
                break
            if not multi[j]:
                k = j
                while k < len(lines) and not multi[k] and k - j < 3:
                    k += 1
                if k >= len(lines) or not multi[k] or lines[k].top - lines[k - 1].bottom > 2.5 * pitch(ln.size):
                    break
                if ln.x1 - ln.x0 > 0.6 * (max(l.x1 for l in lines) - min(l.x0 for l in lines)):
                    break   # a full-width prose line ends the table
            j += 1
        if sum(multi[i:j]) >= 3:
            table = _build_spacing_table(lines[i:j], segs[i:j], pitch)
            if table is not None:
                found.append((i, j, table))
                i = j
                continue
        i += 1
    return found


def _build_spacing_table(lines: list[Line], segs, pitch) -> Table | None:
    spans = sorted(_span(s) for ss, ln in zip(segs, lines) if len(ss) >= 2 for s in ss)
    bands: list[list[float]] = []
    for x0, x1 in spans:
        if bands and x0 <= bands[-1][1] + 2:
            bands[-1][1] = max(bands[-1][1], x1)
        else:
            bands.append([x0, x1])
    if len(bands) < 2:
        return None

    def band_of(seg) -> int:
        x0, x1 = _span(seg)
        best, best_overlap = 0, -1e9
        for k, (b0, b1) in enumerate(bands):
            overlap = min(x1, b1) - max(x0, b0)
            if overlap > best_overlap:
                best, best_overlap = k, overlap
        return best

    # Each line becomes {band: [segments]}.
    placed = []
    for ss in segs:
        cells: dict[int, list[Glyph]] = defaultdict(list)
        for s in ss:
            cells[band_of(s)].extend(s)
        placed.append(cells)
    used_bands = {k for cells in placed for k in cells}
    if len(used_bands) < 2:
        return None

    def numeric_bands(cells) -> set[int]:
        return {k for k, gl in cells.items() if is_numeric(glyph_text(gl))}

    rows: list[list[int]] = []   # line indexes per row
    for idx, ln in enumerate(lines):
        if rows:
            last = rows[-1]
            prev = lines[last[-1]]
            tight = ln.base - prev.base <= 1.35 * pitch(prev.size)
            row_cells = defaultdict(list)
            for li in last:
                for k, gl in placed[li].items():
                    row_cells[k].extend(gl)
            conflict = bool(numeric_bands(row_cells) & numeric_bands(placed[idx]))
            full_row = (0 in placed[idx] and any(k > 0 for k in placed[idx])
                        and any(k > 0 for k in row_cells))
            if tight and not conflict and not full_row:
                last.append(idx)
                continue
        rows.append([idx])

    order = sorted(used_bands)
    grid: list[list[Cell]] = []
    for row in rows:
        cells = {k: [] for k in order}
        for li in row:
            for k, gl in placed[li].items():
                cells[k].extend(gl)
        grid.append([Cell(glyphs=cells[k]) for k in order])
    if len(grid) < 2:
        return None
    all_glyphs = [g for ln in lines for g in ln.ink]
    table = Table(grid, lines[0].page, lines[0].top, "spacing",
                  (min(g.x0 for g in all_glyphs), lines[0].top,
                   max(g.x1 for g in all_glyphs), lines[-1].bottom))
    mark_headers(table)
    return table


# --------------------------------------------------------------- headers --

def mark_headers(table: Table, trust_tags: bool = False) -> None:
    """Mark header rows and row-header columns.

    Tagged TH cells are kept as they are; otherwise headers are inferred:
    leading rows with text above numeric columns are column headers, and a
    first column of labels next to numeric data holds row headers.
    """
    rows = table.rows
    if not rows:
        return
    if trust_tags and any(c.header for c in table.cells()):
        n = 0
        for r in rows:
            cells = [c for c in r if c is not None and c.glyphs]
            if cells and all(c.header for c in cells):
                n += 1
            else:
                break
        table.header_rows = n
        for r in rows[:n]:
            for c in r:
                if c is not None:
                    c.header, c.scope = True, c.scope or "col"
        for r in rows[n:]:
            if r and r[0] is not None and r[0].header:
                r[0].scope = r[0].scope or "row"
        return

    def kind(c: Cell | None) -> str:
        if c is None or not c.glyphs or not c.text.strip():
            return "empty"
        return "num" if is_numeric(c.text) else "text"

    ncols = table.ncols
    kinds = [[kind(c) for c in r] for r in rows]
    numeric_cols = set()
    for j in range(1, ncols):
        col = [k[j] for k in kinds[1:] if j < len(k) and k[j] != "empty"]
        if col and sum(k == "num" for k in col) >= 0.6 * len(col):
            numeric_cols.add(j)
    n = 0
    if numeric_cols:
        for k in kinds[:3]:
            vals = [k[j] for j in numeric_cols if j < len(k)]
            if any(v == "text" for v in vals) and not any(v == "num" for v in vals):
                n += 1
            else:
                break
    else:
        first = [c for c in rows[0] if c is not None and c.glyphs]
        rest = [c for r in rows[1:] for c in r if c is not None and c.glyphs]
        def bold(c):
            ink = [g for g in c.glyphs if not g.is_space]
            return ink and sum(g.bold for g in ink) >= 0.9 * len(ink)
        if first and all(bold(c) for c in first) and not all(bold(c) for c in rest):
            n = 1
    n = min(n, len(rows) - 1)
    table.header_rows = n
    for r in rows[:n]:
        for c in r:
            if c is not None:
                c.header, c.scope = True, "col"
    if numeric_cols:
        labels = [k[0] for k in kinds[n:] if k]
        if labels and sum(v == "text" for v in labels) >= 0.6 * len(labels):
            for r in rows[n:]:
                if r and r[0] is not None and kind(r[0]) == "text":
                    r[0].header, r[0].scope = True, "row"


def is_layout_table(table: Table) -> bool:
    """A table used for page layout rather than data: a single row of boxes,
    or a few columns holding long running prose."""
    if len(table.rows) == 1:
        return True
    if table.ncols > 3:
        return False
    longest = max((len(c.text.split()) for c in table.cells()), default=0)
    return longest >= 40
