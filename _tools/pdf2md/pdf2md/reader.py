"""Low-level PDF reading.

Turns each page into plain data the layout code can work with: glyphs (one per
character, with font style and tag information), ruling lines, filled
rectangles, link rectangles and the cell grids of ruled tables.  When the PDF
is tagged, the structure tree is read too, so every glyph can be traced back to
the paragraph, heading, list item or table cell that owns it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import pdfplumber

try:
    import pikepdf
except ImportError:  # tags are optional; geometry alone still works
    pikepdf = None

_BOLD = re.compile(r"bold|black|heavy|semibold|demi|,b$", re.I)
_ITALIC = re.compile(r"italic|oblique|kursiv|,i$|-it$", re.I)

# Word draws bullets with Symbol/Wingdings glyphs that extract as private-use
# code points.  Map the common ones to real characters.
_PUA = {
    "\uf0b7": "•", "\uf0a7": "▪", "\uf0a8": "□", "\uf06e": "■", "\uf06f": "□",
    "\uf071": "❑", "\uf076": "❖", "\uf0d8": "➢", "\uf0e8": "➔", "\uf0fc": "✓",
    "\uf0fe": "☑", "\uf02d": "-", "\uf0b0": "°", "\uf0a4": "•", "\uf09f": "•",
    "\uf0a1": "○", "\uf0de": "➢", "\uf0f0": "➢", "\uf0e0": "➔",
}
_LIGATURES = {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi",
              "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st"}
_SPACES = set("\u00a0\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
              "\u202f\u205f\u3000\t")
_INVISIBLE = set("\u200b\u200c\u200d\u2060\ufeff")
_CID = re.compile(r"\(cid:\d+\)")

# Structure types that own a run of text as one block.
BLOCK_TYPES = {
    "P", "H", "H1", "H2", "H3", "H4", "H5", "H6", "Title", "LBody", "LI",
    "Lbl", "TD", "TH", "Caption", "TOCI", "BlockQuote", "Note", "Code",
    "Figure", "Formula", "Index", "BibEntry",
}


@dataclass(eq=False)
class StructNode:
    """One element of the PDF tag tree (after RoleMap resolution)."""
    type: str
    parent: "StructNode | None" = None
    children: list["StructNode"] = field(default_factory=list)
    alt: str | None = None
    attrs: dict = field(default_factory=dict)

    def ancestor(self, *types: str) -> "StructNode | None":
        node = self
        while node is not None:
            if node.type in types:
                return node
            node = node.parent
        return None

    @property
    def block(self) -> "StructNode":
        """The nearest ancestor that represents a block of text."""
        node = self
        while node is not None:
            if node.type in BLOCK_TYPES:
                return node
            node = node.parent
        return self


@dataclass(eq=False, slots=True)
class Glyph:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float
    base: float          # baseline, measured from the top of the page
    size: float
    font: str
    bold: bool
    italic: bool
    color: tuple | None
    mcid: int | None
    mtag: str | None     # marked-content tag, e.g. "P", "Span", "Artifact"
    node: StructNode | None = None
    link: str | None = None
    script: int = 0      # +1 superscript, -1 subscript

    @property
    def is_space(self) -> bool:
        return not self.text or self.text.isspace()

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.top + self.bottom) / 2


@dataclass
class PageData:
    index: int                      # 0-based
    width: float
    height: float
    glyphs: list[Glyph]
    hrules: list[tuple[float, float, float]] = field(default_factory=list)  # y, x0, x1
    vrules: list[tuple[float, float, float]] = field(default_factory=list)  # x, top, bottom
    fills: list[tuple[float, float, float, float]] = field(default_factory=list)
    grids: list[list[tuple[float, float, float, float]]] = field(default_factory=list)
    images: list[tuple[float, float, float, float]] = field(default_factory=list)


@dataclass
class DocData:
    pages: list[PageData]
    metadata: dict
    lang: str | None = None
    tagged: bool = False
    outline: list[tuple[int, str, int | None]] = field(default_factory=list)
    unmapped_glyphs: int = 0
    # Outermost tagged Figure elements: (page index, BBox in PDF units or None, node)
    figures: list[tuple[int, tuple | None, StructNode]] = field(default_factory=list)


def clean_char(text: str) -> str:
    if not text:
        return ""
    if text in _PUA:
        return _PUA[text]
    if "(cid:" in text:
        return ""
    out = []
    for ch in text:
        if ch in _SPACES:
            out.append(" ")
        elif ch in _INVISIBLE:
            continue
        else:
            out.append(_LIGATURES.get(ch, ch))
    return "".join(out)


def _font_style(fontname: str, matrix) -> tuple[bool, bool, str]:
    base = fontname.split("+", 1)[-1]
    bold = bool(_BOLD.search(base))
    italic = bool(_ITALIC.search(base))
    if not italic and matrix is not None:
        a, b, c, d = matrix[:4]
        # A synthetic oblique shows up as a horizontal skew in the text matrix.
        if b == 0 and d and abs(c / d) > 0.15:
            italic = True
    return bold, italic, base


# ---------------------------------------------------------------- tag tree --

def _pdf_text(obj) -> str | None:
    if obj is None:
        return None
    try:
        return str(obj).replace("\x00", "").strip() or None
    except Exception:
        return None


def _attrs(obj) -> dict:
    out: dict = {}
    if obj is None:
        return out
    items = list(obj) if isinstance(obj, pikepdf.Array) else [obj]
    for item in items:
        if isinstance(item, pikepdf.Dictionary):
            for key, value in item.items():
                if key in ("/O", "/Type"):
                    continue
                try:
                    if isinstance(value, pikepdf.Name):
                        value = str(value).lstrip("/")
                    elif isinstance(value, pikepdf.Array):
                        value = [float(v) if not isinstance(v, pikepdf.Object) else str(v) for v in value]
                    elif not isinstance(value, (int, float, bool, str)):
                        value = str(value)
                except Exception:
                    value = str(value)
                out[key.lstrip("/")] = value
    return out


def read_struct_tree(path: str):
    """Return (mcid_map, tagged, figures) for a PDF.

    mcid_map maps (page index, MCID) to the StructNode that owns that marked
    content; figures lists the outermost Figure elements.  Untagged files give
    empty results.
    """
    figures: list[tuple[int, tuple | None, StructNode]] = []
    if pikepdf is None:
        return {}, False, figures
    try:
        pdf = pikepdf.open(path)
    except Exception:
        return {}, False, figures
    with pdf:
        root = pdf.Root.get("/StructTreeRoot")
        if root is None:
            return {}, False, figures
        rolemap = {}
        for key, value in dict(root.get("/RoleMap", {})).items():
            rolemap[str(key).lstrip("/")] = str(value).lstrip("/")
        page_index = {p.objgen: i for i, p in enumerate(pdf.pages)}
        mcid_map: dict[tuple[int, int], StructNode] = {}
        seen: set = set()

        def role(name: str) -> str:
            hops = 0
            while name in rolemap and hops < 10:
                name, hops = rolemap[name], hops + 1
            return name

        # Iterative walk: (pdf element, parent node, inherited page index)
        stack = []
        top = root.get("/K")
        kids = list(top) if isinstance(top, pikepdf.Array) else ([top] if top is not None else [])
        for kid in reversed(kids):
            stack.append((kid, None, None))
        while stack:
            el, parent, page = stack.pop()
            if not isinstance(el, pikepdf.Dictionary):
                if isinstance(el, int) and parent is not None and page is not None:
                    mcid_map[(page, el)] = parent
                continue
            if el.is_indirect:
                if el.objgen in seen:
                    continue
                seen.add(el.objgen)
            etype = el.get("/Type")
            if etype == "/MCR":
                pg = el.get("/Pg")
                pidx = page_index.get(pg.objgen, page) if pg is not None else page
                if parent is not None and pidx is not None and "/MCID" in el:
                    mcid_map[(pidx, int(el.MCID))] = parent
                continue
            if etype == "/OBJR" or "/S" not in el:
                continue
            node = StructNode(role(str(el.get("/S")).lstrip("/")), parent)
            if parent is not None:
                parent.children.append(node)
            node.alt = _pdf_text(el.get("/Alt"))
            node.attrs = _attrs(el.get("/A"))
            pg = el.get("/Pg")
            if pg is not None:
                page = page_index.get(pg.objgen, page)
            if node.type == "Figure" and page is not None and (
                    parent is None or parent.ancestor("Figure") is None):
                bbox = node.attrs.get("BBox")
                ok = isinstance(bbox, list) and len(bbox) == 4
                figures.append((page, tuple(bbox) if ok else None, node))
            k = el.get("/K")
            kids = list(k) if isinstance(k, pikepdf.Array) else ([k] if k is not None else [])
            for kid in reversed(kids):
                stack.append((kid, node, page))
        return mcid_map, True, figures


def _outline(path: str) -> list[tuple[int, str, int | None]]:
    if pikepdf is None:
        return []
    out: list = []
    try:
        with pikepdf.open(path) as pdf:
            pages = {p.objgen: i for i, p in enumerate(pdf.pages)}
            with pdf.open_outline() as outline:
                def walk(items, depth):
                    for item in items:
                        page = None
                        try:
                            dest = item.destination
                            if isinstance(dest, pikepdf.Array) and len(dest):
                                page = pages.get(dest[0].objgen)
                        except Exception:
                            pass
                        out.append((depth, item.title, page))
                        walk(item.children, depth + 1)
                walk(outline.root, 1)
    except Exception:
        return []
    return out


# ------------------------------------------------------------ page reading --

def _rules_and_fills(page) -> tuple[list, list, list]:
    hrules, vrules, fills = [], [], []
    for ln in page.lines:
        x0, x1, top, bottom = ln["x0"], ln["x1"], ln["top"], ln["bottom"]
        if abs(bottom - top) < 2 and x1 - x0 > 2:
            hrules.append(((top + bottom) / 2, x0, x1))
        elif abs(x1 - x0) < 2 and bottom - top > 2:
            vrules.append(((x0 + x1) / 2, top, bottom))
    for r in page.rects:
        x0, x1, top, bottom = r["x0"], r["x1"], r["top"], r["bottom"]
        w, h = x1 - x0, bottom - top
        if w >= page.width * 0.95 and h >= page.height * 0.95:
            continue  # page background
        stroked = bool(r.get("stroke")) and not _is_white(r.get("stroking_color"))
        filled = bool(r.get("fill")) and not _is_white(r.get("non_stroking_color"))
        # Thin, elongated rectangles are how Word draws most rules - unless
        # they are white (Word paints white shading behind text in strips).
        if h <= 4 and w >= 2.5 * h and w > 2:
            if filled or stroked:
                hrules.append(((top + bottom) / 2, x0, x1))
        elif w <= 4 and h >= 2.5 * w and h > 2:
            if filled or stroked:
                vrules.append(((x0 + x1) / 2, top, bottom))
        elif w > 4 and h > 4:
            if stroked:
                hrules += [(top, x0, x1), (bottom, x0, x1)]
                vrules += [(x0, top, bottom), (x1, top, bottom)]
            if filled:
                fills.append((x0, top, x1, bottom))
    return hrules, vrules, fills


def _is_white(color) -> bool:
    if color is None:
        return True
    try:
        values = list(color) if isinstance(color, (list, tuple)) else [color]
    except TypeError:
        return False
    if len(values) == 1:
        return values[0] >= 0.97
    if len(values) == 3:
        return min(values) >= 0.97
    if len(values) == 4:  # CMYK
        return max(values) <= 0.03
    return False


def _ruled_grids(page, hrules, vrules) -> list[list[tuple]]:
    """Cell grids of tables drawn with visible rules.

    Only real rules are offered to pdfplumber's lattice finder: the edges of
    filled rectangles (cell shading, white-out strips) would otherwise be
    mistaken for table borders.
    """
    if not hrules or not vrules:
        return []

    def edge(x0, top, x1, bottom):
        return {"x0": x0, "x1": x1, "top": top, "bottom": bottom, "width": x1 - x0,
                "height": bottom - top, "object_type": "line", "doctop": top,
                "page_number": page.page_number}

    settings = {
        "vertical_strategy": "explicit",
        "horizontal_strategy": "explicit",
        "explicit_vertical_lines": [edge(x, t, x, b) for x, t, b in vrules],
        "explicit_horizontal_lines": [edge(x0, y, x1, y) for y, x0, x1 in hrules],
        "snap_tolerance": 3,
        "join_tolerance": 3,
        "intersection_tolerance": 3,
    }
    try:
        tables = page.find_tables(settings)
    except Exception:
        return []
    return [list(t.cells) for t in tables if t.cells]


def read_pdf(path: str, use_tags: bool = True) -> DocData:
    mcid_map, tagged, figures = read_struct_tree(path) if use_tags else ({}, False, [])
    pages: list[PageData] = []
    unmapped = 0
    with pdfplumber.open(path) as pdf:
        metadata = dict(pdf.metadata or {})
        for index, page in enumerate(pdf.pages):
            page = page.dedupe_chars(tolerance=1)
            links = [h for h in page.hyperlinks if h.get("uri")]
            glyphs: list[Glyph] = []
            for c in page.chars:
                if not c.get("upright", True):
                    continue
                if "(cid:" in c["text"]:
                    unmapped += 1
                text = clean_char(c["text"])
                if not text:
                    continue
                matrix = c.get("matrix")
                bold, italic, font = _font_style(c.get("fontname", ""), matrix)
                base = c["bottom"]
                if matrix is not None:
                    base = c["top"] + (c["y1"] - matrix[5])
                mcid = c.get("mcid")
                g = Glyph(
                    text=text, x0=c["x0"], x1=c["x1"], top=c["top"],
                    bottom=c["bottom"], base=base, size=round(c["size"], 2),
                    font=font, bold=bold, italic=italic,
                    color=_color_key(c.get("non_stroking_color")),
                    mcid=mcid, mtag=c.get("tag"),
                    node=mcid_map.get((index, mcid)) if mcid is not None else None,
                )
                glyphs.append(g)
            for h in links:
                for g in glyphs:
                    if h["x0"] < g.cx < h["x1"] and h["top"] - 1 <= g.cy <= h["bottom"] + 1:
                        g.link = h["uri"]
            hrules, vrules, fills = _rules_and_fills(page)
            images = [(im["x0"], im["top"], im["x1"], im["bottom"]) for im in page.images]
            pages.append(PageData(
                index=index, width=float(page.width), height=float(page.height),
                glyphs=glyphs, hrules=hrules, vrules=vrules, fills=fills,
                grids=_ruled_grids(page, hrules, vrules), images=images,
            ))
    lang = None
    if pikepdf is not None:
        try:
            with pikepdf.open(path) as pdf:
                lang = _pdf_text(pdf.Root.get("/Lang"))
        except Exception:
            pass
    return DocData(pages=pages, metadata=metadata, lang=lang, tagged=tagged,
                   outline=_outline(path), unmapped_glyphs=unmapped, figures=figures)


def _color_key(color):
    if color is None:
        return None
    try:
        return tuple(round(float(v), 2) for v in color)
    except TypeError:
        try:
            return (round(float(color), 2),)
        except (TypeError, ValueError):
            return None
