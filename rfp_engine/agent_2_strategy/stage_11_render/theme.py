"""Visual theme for rendered decks: palette, typography, slide geometry and per-archetype column splits.

Everything visual lives here so the renderer never hard-codes a colour, a font or a coordinate.
The palette is a restrained consulting one: deep navy dominates, one warm accent is used sparingly
(section tags, card tags), greys carry secondary text, and RAG colours are reserved for status cells.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from pptx.dml.color import RGBColor

RAG = Literal["R", "A", "G"]


@dataclass(frozen=True)
class Palette:
    """Hex colours (no '#')."""

    navy: str = "0B2545"  # primary: titles, headings, totals, header rows
    navy_soft: str = "1D3A63"  # dark panel on the cover slide
    steel: str = "4F7CAC"  # second data colour, positive waterfall deltas
    steel_light: str = "A8BED6"  # third data colour
    ice: str = "CADCFC"  # light text on navy
    accent: str = "C8642B"  # single warm accent (copper): section tags, card tags
    text: str = "1F2937"  # body text
    muted: str = "5B6472"  # secondary text, axis labels
    faint: str = "8A94A3"  # footers
    panel: str = "F2F4F7"  # tinted panels / cards / tiles
    zebra: str = "F6F7F9"  # alternate table rows
    rule: str = "D5DAE1"  # axis lines, table separators
    white: str = "FFFFFF"
    rag_green: str = "2E7D4F"
    rag_amber: str = "C27C0E"
    rag_red: str = "B23A35"
    negative: str = "B5534A"  # negative waterfall deltas

    @property
    def series(self) -> tuple[str, ...]:
        """Ordered colours for chart series (navy first, then lighter blues, accent, grey)."""
        return (self.navy, self.steel, self.steel_light, self.accent, self.faint)

    def rag_fill(self, status: RAG) -> str:
        """Fill colour for a RAG status."""
        return {"R": self.rag_red, "A": self.rag_amber, "G": self.rag_green}[status]


@dataclass(frozen=True)
class ChipStyle:
    """Look of one callout kind: short caps label, subtle fill, darker text."""

    label: str
    fill: str
    text: str


CALLOUT_STYLES: dict[str, ChipStyle] = {
    "assumption": ChipStyle("ASSUMPTION", "E6EDF6", "24456E"),
    "data_gap": ChipStyle("DATA GAP", "FBF0DC", "7A4F06"),
    "risk": ChipStyle("RISK", "F8E5E3", "8E2C27"),
    "vendor_reported": ChipStyle("VENDOR-REPORTED", "EEEAF5", "4D3F78"),
    "client_ask": ChipStyle("CLIENT ASK", "E3F1EC", "1C5B4B"),
}


@dataclass(frozen=True)
class Geometry:
    """Slide frame in inches (16:9 widescreen)."""

    slide_w: float = 13.333
    slide_h: float = 7.5
    margin_x: float = 0.6
    margin_y: float = 0.5
    tag_top: float = 0.5
    tag_h: float = 0.26
    title_top: float = 0.8
    title_h: float = 0.86  # two lines at 24pt
    content_top: float = 1.95
    heading_h: float = 0.34
    heading_gap: float = 0.12  # between column heading and column body
    gutter: float = 0.5  # between the two columns
    block_gap: float = 0.2  # between cards / tiles
    chip_h: float = 0.44
    chip_gap: float = 0.12
    chips_per_row: int = 3
    footer_h: float = 0.3
    content_footer_gap: float = 0.22

    @property
    def content_w(self) -> float:
        """Usable width between the side margins."""
        return self.slide_w - 2 * self.margin_x

    @property
    def footer_top(self) -> float:
        """Top of the footer line (its bottom sits on the bottom margin)."""
        return self.slide_h - self.margin_y - self.footer_h


@dataclass(frozen=True)
class Sizes:
    """Font sizes in points."""

    tag: float = 11
    title_max: float = 24
    title_min: float = 18
    heading: float = 14
    heading_min: float = 12
    body_max: float = 16
    hard_min: float = 10  # last resort before truncation (12pt+ is used whenever the text fits)
    caption: float = 12
    chip: float = 10
    footer: float = 9
    chart: float = 11
    cover_title_max: float = 40
    cover_title_min: float = 28
    # KPI tile scale steps (number pt, label pt), largest first; the renderer walks down until tiles fit.
    kpi_steps: tuple[tuple[float, float], ...] = ((36, 14), (32, 14), (30, 13), (28, 13), (26, 12), (24, 12), (22, 12), (20, 11), (20, 10))


@dataclass(frozen=True)
class Theme:
    """Complete visual theme. Fonts are restricted to metric-safe faces (Calibri / Arial)."""

    palette: Palette = field(default_factory=Palette)
    geometry: Geometry = field(default_factory=Geometry)
    sizes: Sizes = field(default_factory=Sizes)
    font: str = "Calibri"
    # Left column share of the content width per archetype (right gets the rest).
    column_split: dict[str, float] = field(
        default_factory=lambda: {
            "title": 0.54,
            "exec_summary": 0.5,
            "chart_insight": 0.58,
            "table_insight": 0.58,
            "cards": 0.6,
            "two_text": 0.5,
            "roadmap": 0.62,
            "risks": 0.6,
        }
    )

    def split(self, archetype: str) -> float:
        """Left-column share for an archetype (0.5 for unknown archetypes)."""
        return self.column_split.get(archetype, 0.5)


DEFAULT_THEME = Theme()


def rgb(hex_colour: str) -> RGBColor:
    """Convert a 6-digit hex string to a python-pptx colour."""
    return RGBColor.from_string(hex_colour)


_RAG_WORDS: dict[str, RAG] = {
    "r": "R",
    "red": "R",
    "off track": "R",
    "unrealistic": "R",
    "high": "R",
    "a": "A",
    "amber": "A",
    "y": "A",
    "yellow": "A",
    "at risk": "A",
    "stretch": "A",
    "medium": "A",
    "g": "G",
    "green": "G",
    "on track": "G",
    "realistic": "G",
    "low": "G",
}


def rag_status(cell: str) -> RAG | None:
    """Map a status cell ('R', 'Amber', 'On track', 'Stretch', 'High' risk...) to R/A/G, or None if unrecognised."""
    key = cell.strip().lower().rstrip(".")
    if key in _RAG_WORDS:
        return _RAG_WORDS[key]
    head = key.split(" ")[0].split("-")[0].split("/")[0].rstrip(":,")
    return _RAG_WORDS.get(head) if len(head) > 1 else None
