"""Text measurement and geometric layout checks for rendered decks.

The same measurement model is used twice:
  * by the renderer, to choose font sizes that fit a box before writing it;
  * by :func:`layout_issues`, to re-check a finished ``.pptx`` independently of how it was built.

Widths come from Calibri/Carlito advance widths (metric-compatible fonts), so estimates hold for the
deck in PowerPoint and for the LibreOffice render used for thumbnails.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.shapes.base import BaseShape
from pptx.text.text import _Paragraph
from pptx.util import Emu, Length

# Advance widths in 1/1000 em for ASCII 32..126 (Carlito == Calibri metrics).
_W_REGULAR = (
    226, 326, 401, 498, 507, 715, 682, 221, 303, 303, 498, 498, 250, 306, 252, 386, 507, 507, 507, 507,
    507, 507, 507, 507, 507, 507, 268, 268, 498, 498, 498, 463, 894, 579, 544, 533, 615, 488, 459, 631,
    623, 252, 319, 520, 420, 855, 646, 662, 517, 673, 543, 459, 487, 642, 567, 890, 519, 487, 468, 307,
    386, 307, 498, 498, 291, 479, 525, 423, 525, 498, 305, 471, 525, 230, 239, 455, 230, 799, 525, 527,
    525, 525, 349, 391, 335, 525, 452, 715, 433, 453, 395, 314, 460, 314, 498,
)  # fmt: skip
_W_BOLD = (
    226, 326, 438, 498, 507, 729, 705, 233, 312, 312, 498, 498, 258, 306, 267, 430, 507, 507, 507, 507,
    507, 507, 507, 507, 507, 507, 276, 276, 498, 498, 498, 463, 898, 606, 561, 529, 630, 488, 459, 637,
    631, 267, 331, 547, 423, 874, 659, 676, 532, 686, 563, 473, 495, 653, 591, 906, 551, 520, 478, 325,
    430, 325, 498, 498, 300, 494, 537, 418, 537, 503, 316, 474, 537, 246, 255, 480, 246, 813, 537, 538,
    537, 537, 355, 399, 347, 537, 473, 745, 459, 474, 397, 344, 475, 344, 498,
)  # fmt: skip
_W_OTHER = {"…": 690, "•": 498, "£": 507, "€": 507, "–": 498, "—": 905, "·": 252, "−": 498, "→": 1000, "’": 250, "‘": 250}
_W_DEFAULT = 600  # unknown glyphs: err on the wide side
LINE_HEIGHT = 1.22  # line pitch as a multiple of font size (Calibri, single spacing)
SAFETY = 0.97  # use 97% of the measured width to absorb renderer differences
TOLERANCE_IN = 0.03  # geometric slack when checking a finished deck
DEFAULT_SIZE_PT = 18.0  # PowerPoint default when a run has no explicit size
EMU_PER_IN = 914400
MIN_BLOCK_H_IN = 0.45  # shapes shorter than this (headings, captions) are not a content column


@dataclass(frozen=True)
class Run:
    """A run of text with uniform styling. ``color`` is ignored by measurement."""

    text: str
    size: float
    bold: bool = False
    color: str = ""


@dataclass(frozen=True)
class Para:
    """A paragraph: runs plus spacing (points) and left indent (inches, e.g. for bullets)."""

    runs: tuple[Run, ...]
    space_before: float = 0.0
    space_after: float = 0.0
    indent: float = 0.0
    bullet: bool = False
    align: str = "l"  # l | c | r
    line_spacing: float = 1.0

    @property
    def text(self) -> str:
        """Plain text of the paragraph."""
        return "".join(r.text for r in self.runs)

    @property
    def max_size(self) -> float:
        """Largest font size in the paragraph (drives line pitch)."""
        return max((r.size for r in self.runs if r.text), default=self.runs[0].size if self.runs else DEFAULT_SIZE_PT)


@dataclass
class Box:
    """A rectangle in inches."""

    x: float
    y: float
    w: float
    h: float

    @property
    def right(self) -> float:
        """Right edge."""
        return self.x + self.w

    @property
    def bottom(self) -> float:
        """Bottom edge."""
        return self.y + self.h


def char_width_in(ch: str, size: float, bold: bool) -> float:
    """Advance width of one character in inches."""
    code = ord(ch)
    if 32 <= code <= 126:
        units = (_W_BOLD if bold else _W_REGULAR)[code - 32]
    else:
        units = _W_OTHER.get(ch, _W_DEFAULT)
    return units / 1000 * size / 72


def text_width_in(text: str, size: float, bold: bool = False) -> float:
    """Width of a single line of text in inches."""
    return sum(char_width_in(c, size, bold) for c in text)


def count_lines(runs: tuple[Run, ...] | list[Run], width_in: float) -> int:
    """Number of wrapped lines a paragraph needs in a box of ``width_in`` (greedy word wrap)."""
    width = max(width_in * SAFETY, 0.05)
    chars = [(c, r.size, r.bold) for r in runs for c in r.text]
    if not chars:
        return 1
    lines, line_w, word_w, pending_space = 1, 0.0, 0.0, 0.0
    for c, size, bold in chars + [(" ", 0.0, False)]:
        if c in "\n\v":
            lines, line_w, word_w, pending_space = _flush_word(lines, line_w, word_w, pending_space, width)
            lines, line_w, pending_space = lines + 1, 0.0, 0.0
            continue
        if c == " ":
            lines, line_w, word_w, pending_space = _flush_word(lines, line_w, word_w, pending_space, width)
            pending_space = char_width_in(" ", size, bold) if size else 0.0
            continue
        word_w += char_width_in(c, size, bold)
    return lines


def _flush_word(lines: int, line_w: float, word_w: float, space: float, width: float) -> tuple[int, float, float, float]:
    """Place a finished word on the current line, wrapping (and breaking over-long words) as needed."""
    if word_w == 0:
        return lines, line_w, 0.0, space
    if line_w == 0:
        candidate = word_w
    elif line_w + space + word_w <= width:
        candidate = line_w + space + word_w
    else:
        lines += 1
        candidate = word_w
    while candidate > width:  # a single word wider than the box breaks across lines
        lines += 1
        candidate -= width
    return lines, candidate, 0.0, 0.0


def para_height_in(para: Para, width_in: float) -> float:
    """Height of one paragraph in inches, including its spacing."""
    lines = count_lines(para.runs, width_in - para.indent)
    pitch = para.max_size * LINE_HEIGHT * para.line_spacing / 72
    return lines * pitch + (para.space_before + para.space_after) / 72


def block_height_in(paras: list[Para], width_in: float) -> float:
    """Height of a stack of paragraphs. The last paragraph's space-after does not count."""
    if not paras:
        return 0.0
    return sum(para_height_in(p, width_in) for p in paras) - paras[-1].space_after / 72


def fits(paras: list[Para], width_in: float, height_in: float) -> bool:
    """True if the paragraphs fit in a text area of the given inner size."""
    return block_height_in(paras, width_in) <= height_in


# --------------------------------------------------------------------------------------------------------------
# Checking a finished deck
# --------------------------------------------------------------------------------------------------------------


@dataclass
class _Shape:
    name: str
    box: Box
    frame: bool  # part of the shared slide frame (tag, title, chips, footer) - excluded from column detection
    shape: BaseShape = field(repr=False)


def _inches(v: Length | int | None) -> float:
    return (v or 0) / EMU_PER_IN


def layout_issues(pptx_path: Path) -> list[str]:
    """Check a rendered deck for geometry and fit problems.

    Reports, per slide: shapes outside the slide or inside the side/top/bottom margins, estimated text
    overflow per text box and per table row, overlapping shapes, and slides with fewer than two content
    columns. Frame shapes are recognised by a ``frame:`` name prefix (set by the renderer); every other
    shape counts as content. Returns an empty list for a clean deck.
    """
    prs = Presentation(str(pptx_path))
    sw, sh = _inches(prs.slide_width), _inches(prs.slide_height)
    issues: list[str] = []
    for idx, slide in enumerate(prs.slides, start=1):
        shapes = [
            _Shape(s.name, Box(_inches(s.left), _inches(s.top), _inches(s.width), _inches(s.height)), s.name.startswith("frame:"), s)
            for s in slide.shapes
        ]
        issues += [f"slide {idx}: {msg}" for msg in _slide_issues(shapes, sw, sh)]
    return issues


def _slide_issues(shapes: list[_Shape], sw: float, sh: float) -> list[str]:
    out: list[str] = []
    for s in shapes:
        out += _bounds_issues(s, sw, sh)
        out += _text_issues(s)
    out += _overlap_issues(shapes)
    blocks = [s.box for s in shapes if not s.frame and s.box.h >= MIN_BLOCK_H_IN]  # headings/captions don't count
    if not _has_two_columns(blocks):
        out.append("fewer than 2 content columns")
    return out


def _bounds_issues(s: _Shape, sw: float, sh: float) -> list[str]:
    b, t = s.box, TOLERANCE_IN
    if b.x < -t or b.y < -t or b.right > sw + t or b.bottom > sh + t:
        return [f"'{s.name}' extends outside the slide"]
    margin = 0.5
    if b.x < margin - t or b.right > sw - margin + t or b.y < margin - t or b.bottom > sh - margin + t:
        return [f"'{s.name}' is inside the 0.5in slide margin"]
    return []


def _text_issues(s: _Shape) -> list[str]:
    if s.shape.shape_type == MSO_SHAPE_TYPE.TABLE or getattr(s.shape, "has_table", False):
        return _table_issues(s)
    if not getattr(s.shape, "has_text_frame", False) or not s.shape.text_frame.text.strip():
        return []
    tf = s.shape.text_frame
    inner_w = s.box.w - _inches(tf.margin_left) - _inches(tf.margin_right)
    inner_h = s.box.h - _inches(tf.margin_top) - _inches(tf.margin_bottom)
    need = block_height_in([_read_para(p) for p in tf.paragraphs], inner_w)
    if need > inner_h + TOLERANCE_IN:
        return [f"'{s.name}' text overflows (needs ~{need:.2f}in, box {inner_h:.2f}in)"]
    return []


def _table_issues(s: _Shape) -> list[str]:
    table = s.shape.table
    widths = [_inches(c.width) for c in table.columns]
    total = 0.0
    for row in table.rows:
        need = 0.0
        for cell, w in zip(row.cells, widths):
            inner_w = w - _inches(cell.margin_left) - _inches(cell.margin_right)
            paras = [_read_para(p) for p in cell.text_frame.paragraphs]
            need = max(need, block_height_in(paras, inner_w) + _inches(cell.margin_top) + _inches(cell.margin_bottom))
        total += max(need, _inches(row.height))
    if total > s.box.h + TOLERANCE_IN:
        return [f"'{s.name}' table grows beyond its frame (needs ~{total:.2f}in, frame {s.box.h:.2f}in)"]
    return []


def _read_para(p: _Paragraph) -> Para:
    """Rebuild the measurement model of a python-pptx paragraph."""
    runs = tuple(Run(r.text, (r.font.size.pt if r.font.size else _para_size(p)), bool(r.font.bold)) for r in p.runs) or (
        Run("", _para_size(p)),
    )
    ppr = p._p.pPr
    indent = int(ppr.get("marL", "0")) / EMU_PER_IN if ppr is not None else 0.0
    spacing = p.line_spacing if isinstance(p.line_spacing, float) else 1.0
    return Para(
        runs=runs,
        space_before=p.space_before.pt if p.space_before is not None else 0.0,
        space_after=p.space_after.pt if p.space_after is not None else 0.0,
        indent=indent,
        line_spacing=spacing,
    )


def _para_size(p: _Paragraph) -> float:
    return p.font.size.pt if p.font.size else DEFAULT_SIZE_PT


def _overlap_issues(shapes: list[_Shape]) -> list[str]:
    out = []
    for i, a in enumerate(shapes):
        for b in shapes[i + 1 :]:
            dx = min(a.box.right, b.box.right) - max(a.box.x, b.box.x)
            dy = min(a.box.bottom, b.box.bottom) - max(a.box.y, b.box.y)
            if dx > TOLERANCE_IN and dy > TOLERANCE_IN:
                out.append(f"'{a.name}' overlaps '{b.name}'")
    return out


def _has_two_columns(boxes: list[Box]) -> bool:
    """True if a vertical gutter separates the content into a left and a right group."""
    for cand in boxes:
        x = cand.right
        left = [b for b in boxes if b.right <= x + TOLERANCE_IN]
        right = [b for b in boxes if b.x >= x - TOLERANCE_IN]
        crossing = [b for b in boxes if b.x < x - TOLERANCE_IN and b.right > x + TOLERANCE_IN]
        if left and right and not crossing:
            return True
    return False


def emu(inches: float) -> Emu:
    """Inches to EMU (python-pptx length)."""
    return Emu(round(inches * EMU_PER_IN))
