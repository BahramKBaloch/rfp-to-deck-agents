"""Load an RFP file of any supported format into normalised plain text.

Supported: ``.md`` / ``.markdown`` / ``.txt`` (read as UTF-8), ``.pdf`` (pypdf, page by page) and ``.docx``
(python-docx, paragraphs and tables in document order; tables become ``| a | b |`` rows so KPI tables keep
their structure). Whitespace is normalised *within* lines; line structure is kept so quotes stay locatable.
"""

from __future__ import annotations

import io
import re
from pathlib import Path

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader

TEXT_SUFFIXES = {".md", ".markdown", ".txt"}
_INLINE_WS = re.compile("[ \\t\\f\\v\u00a0\u2000-\u200a\u202f\u205f\u3000]+")
_ZERO_WIDTH = re.compile("[\u200b\u200c\u200d\u2060\ufeff]")
_MANY_BLANKS = re.compile(r"\n{3,}")


def normalise_text(text: str) -> str:
    """Normalise line endings and in-line whitespace, drop zero-width chars, collapse 3+ blank lines to one."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _ZERO_WIDTH.sub("", text)
    lines = [_INLINE_WS.sub(" ", line).strip() for line in text.split("\n")]
    return _MANY_BLANKS.sub("\n\n", "\n".join(lines)).strip() + "\n"


def pdf_bytes_to_text(data: bytes, max_pages: int | None = None) -> str:
    """Extract text from PDF bytes, one block per page (no normalisation)."""
    reader = PdfReader(io.BytesIO(data))
    pages = reader.pages if max_pages is None else reader.pages[:max_pages]
    return "\n\n".join((page.extract_text() or "") for page in pages)


def _paragraph_text(p: Paragraph) -> str:
    text = p.text
    style = (p.style.name if p.style is not None else "") or ""
    if style.startswith("Heading") and text.strip():
        level = "".join(ch for ch in style if ch.isdigit()) or "1"
        return f"{'#' * int(level)} {text}"
    if style.startswith("List") and text.strip():
        return f"- {text}"
    return text


def _table_text(t: Table) -> str:
    rows = []
    for row in t.rows:
        cells = [" ".join(c.text.split()) for c in row.cells]
        rows.append("| " + " | ".join(cells) + " |")
    return "\n".join(rows)


def docx_to_text(path: Path) -> str:
    """Paragraphs and tables of a .docx in document order (headings as '#', list items as '- ')."""
    doc = Document(str(path))
    blocks: list[str] = []
    for child in doc.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            blocks.append(_paragraph_text(Paragraph(child, doc)))
        elif tag == "tbl":
            blocks.append(_table_text(Table(child, doc)))
    return "\n".join(blocks)


def load_rfp_text(path: Path) -> str:
    """Read an RFP (.md/.txt/.pdf/.docx) and return normalised text with line structure preserved."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"RFP file not found: {path}")
    suffix = path.suffix.lower()
    if suffix in TEXT_SUFFIXES:
        raw = path.read_text(encoding="utf-8", errors="replace")
    elif suffix == ".pdf":
        raw = pdf_bytes_to_text(path.read_bytes())
    elif suffix == ".docx":
        raw = docx_to_text(path)
    else:
        raise ValueError(f"unsupported RFP format '{suffix}' (expected .md, .txt, .pdf or .docx)")
    text = normalise_text(raw)
    if not text.strip():
        raise ValueError(f"no text could be extracted from {path} (scanned PDF without OCR?)")
    return text
