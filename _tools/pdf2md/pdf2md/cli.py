"""Command line interface."""
from __future__ import annotations

import argparse
import os
import sys

from .pipeline import convert, save_figures
from .render import HtmlRenderer, MarkdownRenderer, RenderOptions
from .semantics import Options


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="convert.py",
        description="Convert a PDF to semantic Markdown and/or HTML "
                    "(headings, lists, tables with header cells, links).")
    ap.add_argument("pdf", help="input PDF file")
    ap.add_argument("-o", "--output", help="output file (.md or .html); default: print Markdown")
    ap.add_argument("--html", metavar="FILE", help="also write a standalone HTML file")
    ap.add_argument("--fragment", action="store_true", help="HTML without <html>/<head> wrapper")
    ap.add_argument("--profile", choices=["plain", "usab"], default="plain",
                    help="usab: Jekyll front matter, PDF button, contents list and USWDS "
                         "classes as used on access-board.gov (default: plain)")
    ap.add_argument("--permalink", help="Jekyll permalink, e.g. about/cj2027.html (usab profile; "
                                        "the leading slash is optional)")
    ap.add_argument("--pdf-href", help="link target for the PDF button (usab profile)")
    ap.add_argument("--toc", action="store_true", help="add a contents list (on by default with --profile usab)")
    ap.add_argument("--no-toc", action="store_true", help="never add a contents list")
    ap.add_argument("--title", help="document title (default: PDF metadata, else the title page)")
    ap.add_argument("--no-title", action="store_true", help="do not emit the document title as H1")
    ap.add_argument("--no-tags", action="store_true",
                    help="ignore PDF tags and use layout analysis only (to test untagged handling)")
    ap.add_argument("--keep-toc-pages", action="store_true", help="keep the PDF's own table of contents")
    ap.add_argument("--keep-layout-tables", action="store_true",
                    help="keep tables that only arrange prose as tables (default: unwrap them)")
    ap.add_argument("--keep-caps", action="store_true", help="do not title-case ALL CAPS headings")
    ap.add_argument("--images", metavar="DIR",
                    help="folder for figure images (default: <output>-images next to -o)")
    ap.add_argument("--image-url", metavar="URL",
                    help="URL prefix for images in the output (default: relative path; with "
                         "--profile usab: {{ site.baseurl }}/images/<folder name>)")
    ap.add_argument("--no-images", action="store_true", help="do not export figures as images")
    ap.add_argument("--no-runin-headings", action="store_true",
                    help='keep "**Bold Title.** Text..." paragraphs whole instead of splitting '
                         "the bold title into a heading")
    args = ap.parse_args(argv)

    if not os.path.isfile(args.pdf):
        ap.error(f"no such file: {args.pdf}")
    opt = Options(use_tags=not args.no_tags, title_case_caps=not args.keep_caps,
                  linearize_layout_tables=not args.keep_layout_tables,
                  title_heading=not args.no_title, runin_headings=not args.no_runin_headings)
    doc = convert(args.pdf, opt, keep_toc=args.keep_toc_pages)
    if args.title:
        doc.title = args.title
    target = args.output or args.html
    img_dir = None if args.no_images else (
        args.images or (os.path.splitext(target)[0] + "-images" if target else None))
    if img_dir and doc.figures():
        if args.image_url is not None:
            url = args.image_url
        elif args.profile == "usab":
            url = "{{ site.baseurl }}/images/" + os.path.basename(os.path.normpath(img_dir))
        else:
            base = os.path.dirname(os.path.abspath(target)) if target else os.getcwd()
            url = os.path.relpath(os.path.abspath(img_dir), base).replace(os.sep, "/")
        n = save_figures(args.pdf, doc, img_dir, url)
        doc.notes.append(f"Saved {n} figure image(s) to {img_dir}.")
    ropt = RenderOptions(profile=args.profile, title=not args.no_title,
                         toc=(args.toc or args.profile == "usab") and not args.no_toc,
                         permalink=args.permalink, pdf_href=args.pdf_href)

    wrote = []
    if args.output and args.output.lower().endswith((".html", ".htm")):
        _write(args.output, HtmlRenderer(ropt, args.fragment).render(doc))
        wrote.append(args.output)
    elif args.output:
        _write(args.output, MarkdownRenderer(ropt).render(doc))
        wrote.append(args.output)
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stdout.write(MarkdownRenderer(ropt).render(doc))
    if args.html:
        _write(args.html, HtmlRenderer(ropt, args.fragment).render(doc))
        wrote.append(args.html)
    for note in doc.notes:
        print("note:", note, file=sys.stderr)
    for path in wrote:
        print("wrote", path, file=sys.stderr)
    return 0


def _write(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
