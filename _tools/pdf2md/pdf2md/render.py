"""Renderers: Document -> Markdown (kramdown/GFM friendly) or HTML.

Tables are always written as HTML because Markdown pipe tables cannot express
row headers, captions, spans or multi-paragraph cells.  The "usab" profile
adds the conventions used on access-board.gov pages (Jekyll front matter, a
PDF button, a generated contents list and USWDS utility classes).
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass

from .semantics import Document, FigureBlock, Heading, ListBlock, Paragraph, Run, TableBlock, TableCell


@dataclass
class RenderOptions:
    profile: str = "plain"          # plain | usab
    title: bool = True              # emit the document title as H1
    toc: bool = False               # emit a contents list (Markdown only)
    toc_levels: tuple[int, int] = (2, 4)
    permalink: str | None = None
    pdf_href: str | None = None
    banner_title: str = "About the U.S. Access Board"
    table_class: str = "usa-table usa-table--striped"


# --------------------------------------------------------------- inline --

_MD_ESCAPE = re.compile(r"([\\`*_\[\]])")


def _escape_md(text: str) -> str:
    text = _MD_ESCAPE.sub(r"\\\1", text)
    return text.replace("<", "&lt;").replace("{{", "{&#123;").replace("{%", "{&#37;")


def _escape_line_start(text: str) -> str:
    text = re.sub(r"^(\s*)([#>+=-])", r"\1\\\2", text)
    return re.sub(r"^(\s*\d{1,9})([.)])(\s)", r"\1\\\2\3", text)


def _split_ws(text: str) -> tuple[str, str, str]:
    core = text.strip()
    if not core:
        return text, "", ""
    lead = text[: len(text) - len(text.lstrip())]
    trail = text[len(text.rstrip()):]
    return lead, core, trail


def _merge(runs: list[Run]) -> list[Run]:
    out: list[Run] = []
    for r in runs:
        if out and out[-1].same_style(r):
            out[-1] = Run(out[-1].text + r.text, r.bold, r.italic, r.link, r.script)
        else:
            out.append(Run(r.text, r.bold, r.italic, r.link, r.script))
    return out


def _wrap_style(core: str, run: Run, md: bool, before: str, after: str) -> str:
    if run.script == 1:
        core = f"<sup>{core}</sup>"
    elif run.script == -1:
        core = f"<sub>{core}</sub>"
    if not (run.bold or run.italic):
        return core
    # Markdown emphasis needs a non-alphanumeric boundary on both sides.
    safe = md and not (before[-1:].isalnum() or after[:1].isalnum())
    if run.bold and run.italic:
        return f"***{core}***" if safe else f"<strong><em>{core}</em></strong>"
    if run.bold:
        return f"**{core}**" if safe else f"<strong>{core}</strong>"
    return f"*{core}*" if safe else f"<em>{core}</em>"


def _link_parts(body: str) -> tuple[str, str, str]:
    """Split link text into (outside-before, link text, outside-after).

    Link rectangles often catch neighbouring punctuation, as in
    "(www.access-board.gov)," - keep that outside the link, unless a
    bracket pairs with one inside the text, as in "Section 508 (ICT)".
    """
    m = re.match(r"^(\s*[(\[“\"‘']*)(.*?)([)\]”\"’'.,;:!?]*\s*)$", body, flags=re.S)
    if not m or not m.group(2).strip():
        return _split_ws(body)
    lead, core, trail = m.groups()
    if trail and trail[0] in ")]" and {")": "(", "]": "["}[trail[0]] in core:
        core, trail = core + trail[0], trail[1:]
    if lead and lead[-1] in "([" and {"(": ")", "[": "]"}[lead[-1]] in core:
        core, lead = lead[-1] + core, lead[:-1]
    return lead, core, trail


def _url(link: str) -> str:
    """Escape a URL for Markdown, leaving Liquid tags ({{ site.baseurl }}) alone."""
    parts = re.split(r"(\{\{.*?\}\}|\{%.*?%\})", link.strip())
    return "".join(p if p.startswith("{") else
                   p.replace(" ", "%20").replace("(", "%28").replace(")", "%29") for p in parts)


def inline(runs: list[Run], md: bool = True) -> str:
    """Render styled runs.  md=False produces HTML."""
    runs = _merge(runs)
    texts = [r.text for r in runs]
    pieces: list[str] = []
    i = 0
    while i < len(runs):
        link = runs[i].link
        j = i
        while j < len(runs) and runs[j].link == link:
            j += 1
        group = []
        for k in range(i, j):
            lead, core, trail = _split_ws(runs[k].text)
            if not core:
                group.append(runs[k].text if md else html.escape(runs[k].text, quote=False))
                continue
            before = "".join(texts[:k]) + lead
            after = trail + "".join(texts[k + 1:])
            esc = _escape_md(core) if md else html.escape(core, quote=False)
            group.append(lead + _wrap_style(esc, runs[k], md, before, after) + trail)
        body = "".join(group)
        if link:
            lead, core, trail = _link_parts(body)
            if md:
                body = f"{lead}[{core}]({_url(link)}){trail}"
            else:
                body = f'{lead}<a href="{html.escape(link)}">{core}</a>{trail}'
        pieces.append(body)
        i = j
    return re.sub(r"[ \t]{2,}", " ", "".join(pieces)).strip()


# ---------------------------------------------------------------- slugs --

class Slugger:
    """kramdown's auto_ids algorithm (also what the site's TOC links use)."""

    def __init__(self) -> None:
        self.used: dict[str, int] = {}

    def __call__(self, text: str) -> str:
        slug = re.sub(r"^[^a-zA-Z]+", "", text)
        slug = re.sub(r"[^a-zA-Z0-9 -]", "", slug).replace(" ", "-").lower() or "section"
        if slug in self.used:
            self.used[slug] += 1
            return f"{slug}-{self.used[slug]}"
        self.used[slug] = 0
        return slug


# --------------------------------------------------------------- tables --

def _cell_html(cell: TableCell) -> str:
    parts = []
    for c in cell.content:
        if isinstance(c, Paragraph):
            parts.append("<br>".join(inline(line, md=False) for line in c.lines))
        elif isinstance(c, ListBlock):
            parts.append(_list_html(c))
    if len(parts) > 1:
        return "".join(p if p.startswith(("<ul", "<ol")) else f"<p>{p}</p>" for p in parts)
    return parts[0] if parts else ""


def table_html(t: TableBlock, opt: RenderOptions, indent: str = "",
               numeric_class: str | None = None) -> str:
    usab = opt.profile == "usab"
    numeric_class = "text-right" if usab else numeric_class
    cls = f' class="{opt.table_class}"' if usab and opt.table_class else ""
    out = [f"{indent}<table{cls}>"]
    if t.caption:
        out.append(f"{indent}  <caption>{inline(t.caption, md=False)}</caption>")

    def row_html(row, head: bool) -> list[str]:
        lines = [f"{indent}    <tr>"]
        for cell in row:
            if cell is None:
                continue
            attrs = ""
            if cell.rowspan > 1:
                attrs += f' rowspan="{cell.rowspan}"'
            if cell.colspan > 1:
                attrs += f' colspan="{cell.colspan}"'
            content = _cell_html(cell)
            if cell.header and content:
                scope = cell.scope or ("col" if head else "row")
                cls = ' class="text-center"' if usab and scope == "col" else ""
                lines.append(f'{indent}      <th scope="{scope}"{cls}{attrs}>{content}</th>')
            else:
                cls = f' class="{numeric_class}"' if numeric_class and cell.numeric else ""
                lines.append(f"{indent}      <td{cls}{attrs}>{content}</td>")
        lines.append(f"{indent}    </tr>")
        return lines

    if t.header_rows:
        out.append(f"{indent}  <thead>")
        for row in t.rows[: t.header_rows]:
            out += row_html(row, True)
        out.append(f"{indent}  </thead>")
    out.append(f"{indent}  <tbody>")
    for row in t.rows[t.header_rows:]:
        out += row_html(row, False)
    out.append(f"{indent}  </tbody>")
    out.append(f"{indent}</table>")
    return "\n".join(out)


def figure_html(f: FigureBlock, md: bool) -> str:
    """A figure as an image (plus <figure>/<figcaption> when captioned).
    Missing alt text is flagged rather than silently left empty."""
    todo = "" if f.alt else "<!-- TODO: add alt text describing this figure -->\n"
    if f.src is None:
        what = f": {f.alt}" if f.alt else ""
        return f"<!-- Figure from page {f.page + 1} not exported{what} -->"
    alt = html.escape(" ".join(f.alt.split()))
    if f.caption:
        return (f"{todo}<figure>\n  <img src=\"{html.escape(f.src)}\" alt=\"{alt}\">\n"
                f"  <figcaption>{inline(f.caption, md=False)}</figcaption>\n</figure>")
    if md:
        return f"{todo}![{_escape_md(' '.join(f.alt.split()))}]({_url(f.src)})"
    return f"{todo}<img src=\"{html.escape(f.src)}\" alt=\"{alt}\">"


def _list_html(lst: ListBlock) -> str:
    tag = "ol" if lst.ordered else "ul"
    attrs = ""
    if lst.ordered and lst.start != 1:
        attrs += f' start="{lst.start}"'
    if lst.ordered and lst.style != "1":
        attrs += f' type="{lst.style}"'
    items = []
    for item in lst.items:
        parts = []
        for c in item.content:
            if isinstance(c, Paragraph):
                parts.append("<br>".join(inline(line, md=False) for line in c.lines))
            elif isinstance(c, ListBlock):
                parts.append(_list_html(c))
        items.append("<li>" + "".join(parts) + "</li>")
    return f"<{tag}{attrs}>" + "".join(items) + f"</{tag}>"


# ------------------------------------------------------------- markdown --

class MarkdownRenderer:
    def __init__(self, opt: RenderOptions):
        self.opt = opt

    def render(self, doc: Document) -> str:
        usab = self.opt.profile == "usab"
        parts: list[str] = []
        if usab:
            permalink = self.opt.permalink or "about/" + re.sub(r"\.pdf$", ".html", doc.source, flags=re.I)
            permalink = "/" + permalink.lstrip("/")
            parts.append("\n".join([
                "---",
                f"title: {_yaml(doc.title)}",
                "layout: page",
                "toc: sidenav.html",
                f"banner-title: {_yaml(self.opt.banner_title)}",
                f"permalink: {permalink}",
                "---",
            ]))
            parts.append("# {{ page.title }} <!-- omit in toc -->")
            href = self.opt.pdf_href or "{{ site.baseurl }}/files/" + doc.source
            parts.append(
                '<div class="pdf-button-container">\n'
                f'  <a target="_blank" class="usa-button pdf-button float-right" '
                f'title="{html.escape(doc.title)} in PDF format" href="{href}">PDF</a>\n'
                "</div>")
        elif self.opt.title and doc.title:
            parts.append("# " + _escape_md(doc.title))
        body = self.blocks(doc.blocks)
        if self.opt.toc:
            toc = self.toc(doc.blocks)
            if toc:
                head = "## Contents <!-- omit in toc -->" if usab else "## Contents"
                parts += [head, toc, "* * *"]
        parts += body
        return "\n\n".join(p for p in parts if p).rstrip() + "\n"

    def blocks(self, blocks: list) -> list[str]:
        out: list[str] = []
        usab = self.opt.profile == "usab"
        skip = False
        for i, b in enumerate(blocks):
            if skip:
                skip = False
                continue
            if isinstance(b, Heading):
                nxt = blocks[i + 1] if i + 1 < len(blocks) else None
                if usab and b.runin and b.italic and isinstance(nxt, Paragraph):
                    # The site's pattern for a minor heading set tight against its paragraph.
                    level = b.level
                    para = "<br>".join(inline(line, md=False) for line in nxt.lines)
                    out.append(
                        f'<h{level} class="margin-bottom-0"><em>{inline(b.runs, md=False)}</em></h{level}>\n'
                        f'<p class="border-top-0 margin-top-0 padding-top-0">{para}</p>')
                    skip = True
                    continue
                out.append("#" * b.level + " " + inline(b.runs))
            elif isinstance(b, Paragraph):
                out.append(self.paragraph(b))
            elif isinstance(b, ListBlock):
                out.append("\n".join(self.list_lines(b, "")))
            elif isinstance(b, TableBlock):
                out.append(table_html(b, self.opt))
            elif isinstance(b, FigureBlock):
                out.append(figure_html(b, md=True))
        return out

    @staticmethod
    def paragraph(p: Paragraph) -> str:
        lines = [_escape_line_start(inline(line)) for line in p.lines]
        return "<br>\n".join(lines)

    def list_lines(self, lst: ListBlock, indent: str) -> list[str]:
        lines: list[str] = []
        for k, item in enumerate(lst.items):
            marker = f"{lst.start + k}." if lst.ordered else "*"
            pad = indent + " " * (len(marker) + 1)
            first = True
            for c in item.content:
                if isinstance(c, Paragraph):
                    text = self.paragraph(c).replace("<br>\n", "<br>\n" + pad)
                    if first:
                        lines.append(f"{indent}{marker} {text}")
                    else:
                        lines += ["", pad + text]
                elif isinstance(c, ListBlock):
                    if first:
                        lines.append(f"{indent}{marker}")
                    lines += self.list_lines(c, pad)
                first = False
            if first:
                lines.append(f"{indent}{marker}")
        return lines

    def toc(self, blocks: list) -> str:
        slug = Slugger()
        lo, hi = self.opt.toc_levels
        usab = self.opt.profile == "usab"
        entries = []
        if usab:
            slug("{{ page.title }}")
        for i, b in enumerate(blocks):
            if not isinstance(b, Heading):
                continue
            nxt = blocks[i + 1] if i + 1 < len(blocks) else None
            if usab and b.runin and b.italic and isinstance(nxt, Paragraph):
                continue   # written as raw HTML, so kramdown gives it no id
            text = " ".join(inline(b.runs, md=False).split())
            plain = html.unescape(re.sub(r"<[^>]+>", "", text))
            anchor = slug(plain)
            if lo <= b.level <= hi:
                entries.append((b.level, plain, anchor))
        if not entries:
            return ""
        base = min(level for level, _, _ in entries)
        return "\n".join("  " * (level - base) + f"- [{_escape_md(text)}](#{anchor})"
                         for level, text, anchor in entries)


def _yaml(value: str) -> str:
    if re.search(r"[:#&*!|>'\"%@`{}\[\],]", value) or value != value.strip():
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return value


# ----------------------------------------------------------------- html --

_CSS = """
body { font-family: system-ui, sans-serif; line-height: 1.5; margin: 0; color: #1b1b1b; background: #fff; }
main { max-width: 52rem; margin: 0 auto; padding: 1.5rem 1rem 4rem; }
table { border-collapse: collapse; margin: 1.5rem 0; }
caption { text-align: left; font-weight: 700; margin-bottom: .5rem; }
th, td { border: 1px solid #a9aeb1; padding: .4rem .6rem; vertical-align: top; text-align: left; }
thead th { background: #f0f0f0; }
td.num { text-align: right; }
"""


class HtmlRenderer:
    def __init__(self, opt: RenderOptions, fragment: bool = False):
        self.opt = opt
        self.fragment = fragment

    def render(self, doc: Document) -> str:
        slug = Slugger()
        body: list[str] = []
        if self.opt.title and doc.title:
            body.append(f"<h1>{html.escape(doc.title)}</h1>")
        for b in doc.blocks:
            if isinstance(b, Heading):
                text = inline(b.runs, md=False)
                anchor = slug(html.unescape(re.sub(r"<[^>]+>", "", text)))
                body.append(f'<h{b.level} id="{anchor}">{text}</h{b.level}>')
            elif isinstance(b, Paragraph):
                body.append("<p>" + "<br>\n".join(inline(line, md=False) for line in b.lines) + "</p>")
            elif isinstance(b, ListBlock):
                body.append(_list_html(b))
            elif isinstance(b, TableBlock):
                body.append(table_html(b, self.opt, numeric_class="num"))
            elif isinstance(b, FigureBlock):
                body.append(figure_html(b, md=False))
        content = "\n".join(body)
        if self.fragment:
            return content + "\n"
        lang = f' lang="{html.escape(doc.lang)}"' if doc.lang else ""
        return (f"<!DOCTYPE html>\n<html{lang}>\n<head>\n<meta charset=\"utf-8\">\n"
                f"<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
                f"<title>{html.escape(doc.title)}</title>\n<style>{_CSS}</style>\n</head>\n"
                f"<body>\n<main>\n{content}\n</main>\n</body>\n</html>\n")
