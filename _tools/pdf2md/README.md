# pdf2md: turn a PDF into a web page

This tool reads a PDF and writes a Markdown file for the website. It keeps:

- headings, at the right levels
- paragraphs, with bold, italic and links
- bulleted and numbered lists
- tables, with header cells marked so screen readers can read them
- images, with the alt text the PDF gives them

What you get is a **first draft**. Always compare it with the PDF before it goes on the site.

The tool lives in `_tools\pdf2md`. Jekyll skips folders whose names start with `_`, so nothing in here shows up on the website.

## Words used in this guide

- **Terminal**: the command window in VS Code (menu **Terminal > New Terminal**). This guide uses PowerShell, the Windows default.
- **Repository folder**: the top folder of the website code, `usab-uswds`. Run every command from there. The terminal prompt shows where you are, for example `PS C:\...\usab-uswds>`.
- **Draft**: the Markdown file the tool writes.
- **Settings block**: the lines between the two `---` lines at the top of a page (title, web address and so on). Jekyll calls it "front matter".

## One-time setup

If the folder `_tools\pdf2md\.venv` already exists, skip this section.

The tool needs Python 3.10 or later and three Python libraries. These commands make a private copy of Python inside the tool's folder (`.venv`) and install the libraries there, so nothing else on the computer changes:

```powershell
python -m venv _tools\pdf2md\.venv
_tools\pdf2md\.venv\Scripts\python.exe -m pip install -r _tools\pdf2md\requirements.txt
```

If the first command fails, or picks up the wrong Python (Inkscape installs its own), replace `python` with the full path to Python, for example `C:\Users\<you>\AppData\Local\Programs\Python\Python313\python.exe`.

## Convert a PDF, step by step

The example converts the yearly Performance and Accountability Report (PAR). Change the names to suit your PDF.

### Step 1. Give the PDF a short name and put it in `files`

The website keeps its PDFs in the `files` folder. Name the file in lowercase, with hyphens and no spaces, like the files already there: for example `files\usab-par-fy2026.pdf`.

This matters because:

- the tool names the images after the PDF, and spaces make messy web addresses
- the draft's PDF button links to `files/<the PDF's name>`
- a PDF left inside `_pages` gets published by Jekyll at an address no page links to

### Step 2. Open a terminal in the repository folder

In VS Code, choose **Terminal > New Terminal**.

### Step 3. Tell PowerShell where the tool's Python is

```powershell
$py = "_tools\pdf2md\.venv\Scripts\python.exe"
```

`$py` is a short name for the long path. It lasts until you close the terminal. In a new terminal, run this line again.

### Step 4. Run the tool

This is one command written over three lines. The backtick (`` ` ``) at the end of a line tells PowerShell that the command continues on the next line. Copy all three lines together.

```powershell
& $py _tools\pdf2md\convert.py files\usab-par-fy2026.pdf --profile usab `
    --title "Performance and Accountability Report" --permalink about/par.html `
    --images _tools\pdf2md\work\images\par-fy2026 -o _tools\pdf2md\work\par-fy2026-draft.md
```

What each part means:

| Part | Meaning |
| --- | --- |
| `& $py _tools\pdf2md\convert.py` | Run the tool with its own Python. |
| `files\usab-par-fy2026.pdf` | The PDF to read. |
| `--profile usab` | Write the page the way this website does: a settings block, a PDF button, a contents list, and the site's table styles. |
| `--title "..."` | The page title. Without it, the tool takes the title from the PDF. |
| `--permalink about/par.html` | The page's web address, without the first `/`. |
| `--images ...\par-fy2026` | The folder for the images the tool pulls out of the PDF. The last folder name, `par-fy2026`, is also the folder the draft expects under the site's `images` folder. |
| `-o ...\par-fy2026-draft.md` | Where to write the draft. |

Write drafts into `_tools\pdf2md\work`. Git ignores that folder, and the tool creates it if it is missing.

Never point `-o` at a page in `_pages` that someone has edited. The tool replaces the file without asking.

### Step 5. Read the messages

When the tool is done, the last line starts with `wrote` and names the draft. Lines above it that start with `note:` tell you what needs attention:

| Message | What to do |
| --- | --- |
| `N figure(s) have no alt text in the PDF` | Search the draft for `TODO: add alt text` and write a description for each of those images. |
| `Dropped table-of-contents entries on page(s) N` | Nothing. The PDF's own contents page was left out, because the web page gets its own contents list. |
| `Saved N figure image(s) to ...` | Nothing yet. You choose which images to use in step 6. |
| `No text found - this looks like a scanned PDF` | The PDF is only pictures of pages. Run text recognition (OCR) on it in Acrobat, then start again. |
| `N glyphs had no Unicode mapping and were dropped` | Some characters could not be read. Compare the draft with the PDF closely, or ask for a better export of the PDF. |

If you see red error text and no `wrote` line, no draft was written. Copy the error text for whoever maintains the tool.

### Step 6. Check the draft against the PDF

Open the draft in VS Code beside the PDF and go through it from top to bottom.

- **Top of the page.** Cover-page text comes through as lines of bold text. Delete or rewrite them.
- **Heading levels.** `##` is a main section, `###` a section inside it, and so on. The tool guesses levels from the size and style of the text, and sometimes guesses wrong. Fix headings at the wrong level, and turn "headings" that are really pieces of a table back into table text.
- **Broken words.** Some PDFs space letters oddly, so a word can come out split, like `Ke y` or `Prog ram`. Look in the headings and in the contents list at the top.
- **Tables.** Check every number against the PDF. Make sure the header row is right, delete empty rows, and add a caption if the table needs one.
- **Images.** Search for `TODO: add alt text`. Copy only the images you use into the site's `images` folder, for example `images\par-fy2026`. The site may already have some of them, such as logos and signatures; reuse those instead.
- **Links.** Check that they go where they should.

### Step 7. Put it on the site

Copy the checked text into the page under `_pages`, and add the PDF and any new images. Then commit on a feature branch, check the branch preview, and open a pull request into `beta`.

## Recipes

### A new Budget Justification (CJ) page

The CJ is a single page. Convert it, check the draft, then save it as the new page, for example `_pages\about\budget-performance\cj-2028.md`, and copy the images you use into `images\cj-2028`.

```powershell
& $py _tools\pdf2md\convert.py files\usab-cbj-fy2028.pdf --profile usab `
    --title "Budget Justification & Agency Performance Plan" --permalink about/cj2028.html `
    --images _tools\pdf2md\work\images\cj-2028 -o _tools\pdf2md\work\cj-2028.md
```

### The yearly Performance and Accountability Report (PAR)

The PAR page is built from pieces. `_pages\about\budget-performance\par.md` is the frame: it holds the cover, the agency head message, the contents list, the statement headings and some notes. It pulls in the rest from a folder for the year, with lines like this:

```liquid
{% include_relative par-fy2025/par-fy2025-10-mda.md %}
```

Each year:

1. Convert the PDF with the command in step 4. One draft holds the whole report.
2. Make the new year's folder: copy `par-fy2025` to `par-fy2026`, and rename each file in it from `fy2025` to `fy2026`.
3. Replace what is in each file with the matching part of the draft. The files have no settings block; they start straight with the content.

   | File name ends with | Part of the report |
   | --- | --- |
   | `-10-mda.md` | Management Discussion and Analysis |
   | `-21-goal1.md` to `-24-goal4.md` | Goals 1 to 4 |
   | `-25-so.md` | Stewardship Objective |
   | `-30-iar.md` | Independent Auditor's Report |
   | `-41-bs.html` | Balance Sheet table |
   | `-42-snc.html` | Statement of Net Cost table |
   | `-43-scnp.html` | Statement of Changes in Net Position table |
   | `-44-sbr.html` | Statement of Budgetary Resources table |
   | `-51-note1.md` | Note 1 |
   | `-52-...` and on | The tables in the other notes |

   The statement tables on the site were built by hand, with the `par-money` style and grouped rows. It is often easier to type this year's numbers into last year's table than to use the tool's table. Either way, check every number against the PDF.
4. To keep last year's report online, copy `par.md` to `par-fy2025\par-fy2025.md`. In the copy:
   - change `permalink` to `/about/par2025.html`, and the year in `banner-subtitle`
   - remove `par-fy2025/` from each `include_relative` line, because the copy now sits inside that folder

   `par-fy2023\par-fy2023.md` is a finished example.
5. Update `par.md` for the new year: change `par-fy2025` to `par-fy2026` in the `include_relative` lines, then update the dates, the years, the agency head message, and the note text written directly in `par.md`.
6. Watch for notes that were added or removed. When the numbering changes, update the note headings, the "(Note N)" links in the statement tables, and the contents list.

## Other options

Run `& $py _tools\pdf2md\convert.py --help` for the full list. The ones you are most likely to need:

| Option | What it does |
| --- | --- |
| `--keep-layout-tables` | Keeps boxes of text that the PDF draws as tables (like the "Cost Discussion" boxes in the CJ) as tables. Without it, they become headings and paragraphs. |
| `--no-runin-headings` | Leaves paragraphs that start with a bold title ("**Bold Title.** Text...") whole. Without it, the bold title becomes its own heading. |
| `--keep-caps` | Leaves ALL CAPS headings in capitals. Without it, they become Title Case. |
| `--pdf-href` | Where the PDF button links, if not `files/<the PDF's name>`. |
| `--no-toc` | Leaves out the contents list. |
| `--no-images` | Does not save images. |
| `--html FILE` | Also writes an HTML version of the draft. |
| `--no-tags` | Ignores the PDF's accessibility tags. Only useful for testing the tool. |

## What the tool cannot do

- **Scanned PDFs.** It cannot read pictures of text. Run OCR in Acrobat first ("Recognize Text").
- **Columns.** It reads each page as one column. Pages with two or more columns of text come out in the wrong order.
- **Drawn charts.** A chart drawn with lines and shapes (not pasted in as a picture) in a PDF without tags is not recognized as an image. Its labels come out as loose words.
- **Footnotes** stay as text where they appear. They are not linked.
- **Heading levels** follow how the text looks. When the PDF styles a heading wrongly, fix the level by hand.

## For people changing the tool

### How it works

1. `reader.py` reads every character with its font, size, position and link, plus the lines and boxes drawn on the page, and the PDF's tags if it has them (`pdfplumber` and `pikepdf`).
2. `layout.py` groups characters into lines, removes running headers, footers, page numbers and contents pages, and splits the lines into paragraphs. It uses spacing, indents, style changes, list markers, and a "would the next word have fit on this line" test.
3. `tables.py` finds tables in three ways: from the PDF's tags (tags say which text is in which cell; the position on the page places the cell in the grid), from ruling lines, and from columns of aligned text with no lines. Single-row boxes and tables of long text are treated as layout and unwrapped.
4. `semantics.py` decides what each block is:
   - **headings**: larger, bold, italic and alone on a line, or ALL CAPS. Levels come from ranking the heading styles, without skipping levels. An "Appendix X" heading contains the same-styled sections after it.
   - **lists and captions**
   - **run-in titles**: bold titles at the start of a paragraph
   - **text cleanup**: small caps go back to normal case, and ALL CAPS headings become Title Case. Words the document itself writes in capitals, such as ADA or FY, stay in capitals.
5. `render.py` writes Markdown or HTML. Tables are always HTML, because Markdown tables cannot mark row headers.

Tags are used only as hints, because Word exports often tag things wrongly. In the FY 2027 CJ, for example, contents-page entries are tagged as headings, the italic sub-headings are tagged as paragraphs, one table lists merged cells in the wrong rows, and the "Cost Discussion" table puts text from different rows into one cell. Tagged tables whose cells overlap on the page are ignored, and the ruling-line method handles them instead.

### Checking quality

`evaluate.py` compares a draft with a hand-made page. It lines the two up word by word and scores how much text was found, whether each piece has the same role (heading, paragraph, list item or table cell), the headings and their levels, and the table cells, header cells, emphasis and links.

```powershell
& $py _tools\pdf2md\evaluate.py _tools\pdf2md\work\cj-2027.md _pages\about\budget-performance\cj-2027.md --ignore-heading Contents -v
```

`regress.py` converts every PDF that has a hand-made page, with and without tags, and prints a score table. Run it after changing the tool, and compare with the table below; the scores should not drop. To add a PDF and page pair, add it to `CASES` in `regress.py`.

```
case                   text F1     roles  headings   h-level     cells     th/td
FY2027 CJ                99.5%     99.9%     98.2%     97.3%     87.5%    100.0%
FY2027 CJ no-tags        99.5%     99.9%     98.2%     97.3%     87.5%    100.0%
FY2024 CJ                99.1%     95.0%     95.9%     79.8%     71.5%     89.9%
FY2024 CJ no-tags        99.0%     96.8%     91.8%     83.3%     72.3%     88.6%
FY2023 CJ                98.5%     93.4%     94.8%     98.2%     75.3%     78.0%
FY2023 CJ no-tags        98.6%     93.3%     94.8%     98.2%     74.9%     77.9%
```

The hand-made pages include editorial changes, so 100% is not the goal:

- In FY 2027, the budget table was split into three tables with captions that are not in the PDF.
- In FY 2023 and FY 2024, the "Cost Discussion" boxes were kept as tables instead of unwrapped.
- In FY 2023, the italic sub-headings were left as plain paragraphs.

With `--keep-layout-tables`, the roles score rises to 99.8% for FY 2024 and 99.3% for FY 2023.
