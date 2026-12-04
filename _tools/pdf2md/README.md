# pdf2md: PDF to Markdown/HTML

Converts a PDF into semantic Markdown (kramdown/GFM) or HTML. The output has:

- headings with levels
- paragraphs, with bold, italic and links kept
- nested lists
- tables with `<th scope>` header cells
- figures with their alt text

It was built against this site's budget documents, but works on any PDF that has a text layer, whether or not the PDF is tagged.

The folder starts with `_`, so Jekyll ignores it.

## Setup

You need Python 3.10 or later. Create a virtual environment once, from the repository root:

```powershell
python -m venv _tools\pdf2md\.venv
_tools\pdf2md\.venv\Scripts\python.exe -m pip install -r _tools\pdf2md\requirements.txt
```

If `python` on your PATH is not a regular Python install (Inkscape ships its own), use the full path to `python.exe` in the first command.

## Converting a PDF

Run the commands from the repository root. `$py` is the virtual environment's Python.

```powershell
$py = "_tools\pdf2md\.venv\Scripts\python.exe"

# A new page for the site: front matter, PDF button, contents list, USWDS table classes
# (-o overwrites its target, so never point it at a hand-edited page)
& $py _tools\pdf2md\convert.py files\usab-cbj-fy2028.pdf --profile usab `
    --permalink about/cj2028.html --title "Budget Justification & Agency Performance Plan" `
    --images images\cj-2028 -o _pages\about\budget-performance\cj-2028.md

# Plain Markdown plus a standalone HTML file
& $py _tools\pdf2md\convert.py some-report.pdf -o some-report.md --html some-report.html
```

The converter prints notes on stderr. They cover things like:

- table-of-contents pages it dropped
- figures with no alt text
- PDFs with no text layer, which need OCR first

Run `convert.py --help` for all options. The ones you are most likely to need:

| Option | Effect |
| --- | --- |
| `--profile usab` | Site conventions: Jekyll front matter, PDF button, a contents list with kramdown anchors, and USWDS classes on tables. Italic run-in sub-headings use the site's `<hN class="margin-bottom-0"><em>` pattern. |
| `--title`, `--permalink` | Front matter values. Without `--title`, the title comes from the PDF metadata, or else the title page. |
| `--images DIR` | Where figure PNGs are written. Defaults to `<output>-images` next to the output. Image URLs are relative, or `{{ site.baseurl }}/images/<folder>` with `--profile usab`; `--image-url` overrides this. |
| `--keep-layout-tables` | Keep tables that only arrange prose (like the "Cost Discussion" boxes) as tables. By default they are unwrapped into headings and paragraphs. |
| `--no-runin-headings` | Keep "**Bold Title.** Text…" paragraphs whole. By default the bold title becomes a heading. |
| `--keep-caps` | Do not title-case ALL CAPS headings. |
| `--no-tags` | Ignore the PDF's tags. Useful to check how an untagged PDF would come out. |

In Git Bash, an argument that starts with `/` is rewritten into a Windows path, so write permalinks without the leading slash (`about/cj2027.html`). The converter adds it back.

## How it works

1. `reader.py` reads every character with its font, size, position and link. It also reads the drawn lines and rectangles, and the tag tree when the PDF has one (`pdfplumber` and `pikepdf`).
2. `layout.py` groups characters into lines. It removes running headers, footers and page numbers, and table-of-contents pages. It then splits lines into paragraph blocks using spacing, indentation, style changes, list markers, and the "would the next word have fit on this line" test.
3. `tables.py` finds tables in three ways:
   - from tags: tags say which text belongs to which cell, but cells are placed on the grid by their position on the page
   - from ruling lines
   - from columns of aligned text with no lines at all

   Single-row boxes and tables of long prose are treated as layout and unwrapped.
4. `semantics.py` decides what each block is:
   - **headings**: larger, bold, italic-and-alone, or ALL CAPS text
   - **heading levels**: the visual styles are ranked and nested without skipping levels. "Appendix X" headings contain the same-styled sections after them.
   - **lists and captions**
   - **run-in titles**: titles at the start of a paragraph
   - **text cleanup**: small caps are restored to normal case, and ALL CAPS headings are title-cased. Words the document itself writes in capitals, such as ADA or FY, stay capitalized.
5. `render.py` writes Markdown or HTML. Tables are always HTML, because Markdown tables cannot mark row headers.

Tags are only used as hints, because Word exports often tag things wrongly. In the FY 2027 PDF, for example:

- contents-page entries are tagged H1
- the italic sub-headings are tagged P
- one table has merged cells listed in the wrong rows
- the "Cost Discussion" table groups text from different rows into one cell

Tagged tables whose cells overlap on the page are ignored, and the ruling-line detector handles them instead.

## Checking the output

After converting, review:

- **Title page**: its text is kept as centered paragraphs; trim it as needed.
- **Heading levels where layout and logic disagree.** For example, sections styled like top-level headings but logically inside an appendix.
- **Tables**: add captions, and decide whether layout tables should be unwrapped.
- **Figures**: search for `TODO: add alt text`, then copy the images folder into the site.

## Measuring quality

`evaluate.py` compares a generated file with a hand-made page. It aligns the two word by word and scores:

- text found
- roles: heading, paragraph, list item or table cell
- headings and their levels
- table cells, header cells, emphasis and links

```powershell
& $py _tools\pdf2md\evaluate.py out.md _pages\about\budget-performance\cj-2027.md --ignore-heading Contents -v
```

`regress.py` converts every PDF that has a hand-made page, with and without tags, and prints the score table. Run it after changing the converter. Add new pairs to `CASES` in `regress.py`.

```
case                   text F1     roles  headings   h-level     cells     th/td
FY2027 CJ                99.5%     99.9%     98.2%     97.3%     87.5%    100.0%
FY2027 CJ no-tags        99.5%     99.9%     98.2%     97.3%     87.5%    100.0%
FY2024 CJ                99.1%     95.0%     95.9%     79.8%     71.5%     89.9%
FY2024 CJ no-tags        99.0%     96.8%     91.8%     83.3%     72.3%     88.6%
FY2023 CJ                98.5%     93.4%     94.8%     98.2%     75.3%     78.0%
FY2023 CJ no-tags        98.6%     93.3%     94.8%     98.2%     74.9%     77.9%
```

The hand-made pages include editorial changes, so 100% is not the target:

- In FY 2027, the budget table was split into three tables with invented captions.
- In FY 2023 and FY 2024, the "Cost Discussion" boxes were kept as tables instead of unwrapped.
- In FY 2023, the italic sub-headings were left as plain paragraphs.

With `--keep-layout-tables`, roles for FY 2024 and FY 2023 rise to 99.8% and 99.3%.

## Limitations

- **No OCR.** Scanned PDFs need a text layer first, for example from Acrobat's "Recognize Text".
- **Single-column reading order.** Pages laid out in two or more text columns come out in the wrong order.
- **Vector charts in untagged PDFs.** A chart drawn as vector graphics (not an image) in an untagged PDF is not detected as a figure, so its labels come out as stray text. Tagged figures and embedded images are handled.
- **Footnotes** stay as text where they appear; references are not linked.
- **Heading levels follow typography.** When the typography contradicts the logical structure, the levels need a manual fix.
