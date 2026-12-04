"""Convert a PDF to Markdown/HTML.  Run `python convert.py --help`."""
import sys

from pdf2md.cli import main

if __name__ == "__main__":
    sys.exit(main())
