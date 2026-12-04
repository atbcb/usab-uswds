"""The conversion pipeline: PDF file -> Document model."""
from __future__ import annotations

import dataclasses
import os
import re
from collections import defaultdict

from .layout import (BULLET_CHARS, Block, DocStats, Line, Segmenter, build_lines,
                     compute_stats, is_numeric, remove_furniture, remove_toc)
from .reader import DocData, Glyph, StructNode, read_pdf
from .semantics import (Classifier, Document, FigureBlock, Options, TableBlock, TableCell,
                        collect_acronyms, features, title_case)
from .tables import Table, is_layout_table, ruled_tables, tagged_tables, whitespace_tables


def convert(path: str, opt: Options | None = None, keep_toc: bool = False) -> Document:
    opt = opt or Options()
    doc = read_pdf(path, use_tags=opt.use_tags)
    pages = doc.pages
    use_tags = opt.use_tags and doc.tagged
    opt = dataclasses.replace(opt, use_tags=use_tags)
    notes: list[str] = []
    if doc.unmapped_glyphs:
        notes.append(f"{doc.unmapped_glyphs} glyphs had no Unicode mapping and were dropped; "
                     "the PDF may need OCR or a better export.")
    if not any(p.glyphs for p in pages):
        notes.append("No text found - this looks like a scanned PDF; run OCR on it first.")

    if use_tags:
        # Tagged PDFs mark running headers/footers as artifacts.
        for p in pages:
            p.glyphs = [g for g in p.glyphs if g.mtag != "Artifact" or g.text in BULLET_CHARS]

    figures_by_page = _find_figures(doc, use_tags)
    missing_alt = sum(1 for figs in figures_by_page.values() for f in figs if not f.alt)
    if missing_alt:
        notes.append(f"{missing_alt} figure(s) have no alt text in the PDF; "
                     "search the output for 'TODO: add alt text'.")

    tables_by_page: dict[int, list[Table]] = defaultdict(list)
    used: set[int] = set()
    if use_tags:
        found, used = tagged_tables(pages)
        for t in found:
            tables_by_page[t.page].append(t)

    page_lines: list[list[Line]] = []
    for p in pages:
        free = [g for g in p.glyphs if id(g) not in used]
        found, taken = ruled_tables(p, free)
        for t in found:
            tables_by_page[p.index].append(t)
        free = [g for g in free if id(g) not in taken]
        page_lines.append(build_lines(free, p.index))

    remove_furniture(page_lines, [p.height for p in pages])
    if not keep_toc:
        toc = remove_toc(page_lines, use_tags)
        if toc:
            notes.append("Dropped table-of-contents entries on page(s) "
                         + ", ".join(str(i + 1) for i in toc) + ".")
    stats = compute_stats(page_lines)

    for i, lines in enumerate(page_lines):
        for start, end, t in reversed(whitespace_tables(lines, stats.line_pitch)):
            del lines[start:end]
            tables_by_page[i].append(t)

    seq: list = []
    for i in range(len(pages)):
        items = ([(ln.top, ln) for ln in page_lines[i]] + [(t.top, t) for t in tables_by_page[i]]
                 + [(f.top, f) for f in figures_by_page.get(i, [])])
        items.sort(key=lambda it: it[0])
        seq.extend(it for _, it in items)
    seq = _merge_split_tables(seq)

    seg = Segmenter(stats, use_tags)
    blocks: list[Block] = []
    run: list[Line] = []
    for item in seq:
        if isinstance(item, Line):
            run.append(item)
            continue
        blocks.extend(seg.split(run))
        run = []
        if isinstance(item, FigureBlock):
            blocks.append(Block(kind="figure", figure=item))
        elif opt.linearize_layout_tables and is_layout_table(item):
            blocks.extend(_linearize(item, stats, use_tags))
        else:
            blocks.append(Block(kind="table", table=item))
    blocks.extend(seg.split(run))
    blocks = _merge_centered(blocks, stats)
    _mark_cover(blocks, stats)

    stats.acronyms = collect_acronyms(blocks)
    clf = Classifier(stats, opt)
    blocks = clf.split_runins(blocks)
    clf.classify(blocks)
    clf.assign_levels(blocks, top=2 if opt.title_heading else 1)
    out = clf.build(blocks, lambda t: build_table(t, stats, opt))
    title = _title(doc.metadata, blocks, stats, path)
    return Document(title=title, lang=doc.lang, blocks=out,
                    source=os.path.basename(path), notes=notes)


def _find_figures(doc: DocData, use_tags: bool) -> dict[int, list[FigureBlock]]:
    """Figures from Figure tags (with their alt text) and embedded images.

    Text inside a figure (labels in an org chart, axis labels) is removed from
    the page so it does not turn into stray paragraphs.
    """
    found: dict[int, list[FigureBlock]] = defaultdict(list)
    tagged_nodes: dict[int, list[StructNode]] = defaultdict(list)
    for pi, bbox, node in (doc.figures if use_tags else []):
        page = doc.pages[pi]
        inner = [g for g in page.glyphs if not g.is_space and _inside_node(g, node)]
        region = None
        if bbox:
            x0, y0, x1, y1 = bbox
            region = (min(x0, x1), page.height - max(y0, y1), max(x0, x1), page.height - min(y0, y1))
        if inner:
            box = (min(g.x0 for g in inner), min(g.top for g in inner),
                   max(g.x1 for g in inner), max(g.bottom for g in inner))
            region = _union(region, box) if region else box
        if region is None or not _plausible(region, page):
            continue
        found[pi].append(FigureBlock(pi, region, alt=node.alt or ""))
        tagged_nodes[pi].append(node)
    for page in doc.pages:
        for im in page.images:
            if not _plausible(im, page):
                continue
            if any(_overlap(im, f.bbox) > 0.5 for f in found[page.index]):
                continue
            found[page.index].append(FigureBlock(page.index, im))
    for page in doc.pages:
        figs = found.get(page.index)
        if not figs:
            continue
        nodes = tagged_nodes.get(page.index, [])
        page.glyphs = [g for g in page.glyphs
                       if not any(_contains(f.bbox, g) for f in figs)
                       and not any(_inside_node(g, n) for n in nodes)]
    return {k: v for k, v in found.items() if v}


def _inside_node(g: Glyph, node: StructNode) -> bool:
    n = g.node
    while n is not None:
        if n is node:
            return True
        n = n.parent
    return False


def _plausible(box, page) -> bool:
    """Skip specks (bullets, rules) and full-page backgrounds or scans."""
    w, h = box[2] - box[0], box[3] - box[1]
    return w >= 24 and h >= 24 and w * h <= 0.6 * page.width * page.height


def _union(a, b):
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _overlap(a, b) -> float:
    """Intersection area as a share of the smaller box."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return w * h / max(small, 1.0)


def _contains(box, g: Glyph) -> bool:
    return box[0] <= g.cx <= box[2] and box[1] <= g.cy <= box[3]


def save_figures(pdf_path: str, doc: Document, folder: str, url_prefix: str,
                 resolution: int = 150) -> int:
    """Render each figure's area to a PNG and point the figure at it."""
    import pdfplumber
    figs = doc.figures()
    if not figs:
        return 0
    os.makedirs(folder, exist_ok=True)
    stem = os.path.splitext(os.path.basename(pdf_path))[0]
    counts: dict[int, int] = defaultdict(int)
    with pdfplumber.open(pdf_path) as pdf:
        for f in figs:
            page = pdf.pages[f.page]
            x0, top, x1, bottom = f.bbox
            box = (max(0, x0 - 2), max(0, top - 2), min(page.width, x1 + 2), min(page.height, bottom + 2))
            counts[f.page] += 1
            name = f"{stem}-p{f.page + 1}-{counts[f.page]}.png"
            page.crop(box).to_image(resolution=resolution).save(os.path.join(folder, name))
            f.src = url_prefix.rstrip("/") + "/" + name if url_prefix else name
    return len(figs)


def _linearize(table: Table, stats: DocStats, use_tags: bool) -> list[Block]:
    """Unwrap a layout table row by row.  Short cells side by side (a label
    and its amount) are read together, line by line; prose cells follow."""
    out: list[Block] = []
    for row in table.rows:
        cells = [c for c in row if c is not None and c.glyphs]
        prose = [c for c in cells if len(c.text.split()) >= 25]
        short = [g for c in cells if c not in prose for g in c.glyphs]
        groups = ([short] if short else []) + [c.glyphs for c in prose]
        for glyphs in groups:
            lines = build_lines(list(glyphs), table.page)
            if lines:
                out.extend(Segmenter(stats, use_tags, right=_wrap_width(lines)).split(lines))
    return out


def _wrap_width(lines: list[Line]) -> float:
    """Where text in a cell wraps.  The cell border is a poor guide (padding,
    indents), so use the longest line instead."""
    return max(ln.x1 for ln in lines)


def _merge_split_tables(seq: list) -> list:
    """Join a ruled table that breaks across a page with its continuation."""
    out: list = []
    for item in seq:
        prev = out[-1] if out else None
        if (isinstance(item, Table) and isinstance(prev, Table)
                and item.page == prev.page + 1 and item.source == prev.source != "tags"
                and item.ncols == prev.ncols
                and abs(item.bbox[0] - prev.bbox[0]) < 6 and abs(item.bbox[2] - prev.bbox[2]) < 6):
            rows = item.rows
            if prev.header_rows and rows and _row_text(rows[0]) == _row_text(prev.rows[0]):
                rows = rows[1:]
            prev.rows.extend(rows)
            continue
        out.append(item)
    return out


def _row_text(row) -> str:
    return "|".join(c.text if c is not None else "" for c in row)


def _merge_centered(blocks: list[Block], stats: DocStats) -> list[Block]:
    """Consecutive short centered lines (title pages, addresses) become one
    block whose line breaks are kept."""
    out: list[Block] = []
    for b in blocks:
        prev = out[-1] if out else None
        if (prev is not None and prev.kind == b.kind == "p" and b.lines and prev.lines
                and prev.page == b.page and _is_centered(prev, stats) and _is_centered(b, stats)
                and prev.gap_after <= 1.3 and prev.lines[-1].style == b.lines[0].style
                and abs(prev.lines[-1].size - b.lines[0].size) < 0.6):
            prev.lines.extend(b.lines)
            prev.gap_after = b.gap_after
            prev.centered = True
            continue
        if b.kind == "p" and b.lines and _is_centered(b, stats):
            b.centered = True
        out.append(b)
    return out


def _mark_cover(blocks: list[Block], stats: DocStats) -> None:
    """A first page of a few short, mostly centered lines is a title page.
    Its large type would otherwise outrank every real heading."""
    first = [b for b in blocks if b.page == 0 and b.kind != "figure"]
    if not first or any(b.kind == "table" for b in first):
        return
    words = sum(len(b.text.split()) for b in first)
    centered = sum(1 for b in first if b.lines and _is_centered(b, stats))
    if words <= 150 and centered >= 0.6 * len(first):
        for b in first:
            b.cover = True


def _is_centered(b: Block, stats: DocStats) -> bool:
    center = (stats.left + stats.right) / 2
    return all(abs((ln.x0 + ln.x1) / 2 - center) < 1.5 * ln.size
               and ln.x0 > stats.left + 2 * ln.size for ln in b.lines)


def build_table(table: Table, stats: DocStats, opt: Options) -> TableBlock:
    rows: list[list[TableCell | None]] = []
    for row in table.rows:
        out_row: list[TableCell | None] = []
        for cell in row:
            if cell is None:
                out_row.append(None)
                continue
            content = _cell_content(cell, table.page, stats, opt)
            text = " ".join(c.text for c in content if hasattr(c, "text")).strip()
            out_row.append(TableCell(content, cell.header, cell.scope, cell.rowspan,
                                     cell.colspan, numeric=is_numeric(text)))
        rows.append(out_row)
    return TableBlock(rows, table.header_rows)


def _cell_content(cell, page: int, stats: DocStats, opt: Options) -> list:
    if not cell.glyphs:
        return []
    lines = build_lines(list(cell.glyphs), page)
    if not lines:
        return []
    blocks = Segmenter(stats, opt.use_tags, right=_wrap_width(lines)).split(lines)
    clf = Classifier(stats, opt)
    clf.classify(blocks)
    for b in blocks:
        if b.kind != "li":
            b.kind = "p"
    return clf.build(blocks, lambda t: build_table(t, stats, opt))


_BAD_TITLE = re.compile(r"\.(docx?|pdf|pptx?|xlsx?)$|^microsoft (word|powerpoint)|^untitled", re.I)


def _title(metadata: dict, blocks: list[Block], stats: DocStats, path: str) -> str:
    title = str(metadata.get("Title") or "").strip()
    if title and not _BAD_TITLE.search(title):
        return title
    first = [b for b in blocks if b.kind != "table" and b.lines and b.page == 0]
    if first:
        best = max(first, key=lambda b: features(b, stats).max_size)
        text = " ".join(best.text.split())
        return title_case(text, stats.acronyms) if text.isupper() else text
    return os.path.splitext(os.path.basename(path))[0]
