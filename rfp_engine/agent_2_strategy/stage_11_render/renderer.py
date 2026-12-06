"""Draws the deck spec as a 16:9 PowerPoint file with python-pptx, then makes the PDF and thumbnails.

Every slide shares one frame - section tag, action title, callout chips, footer (source line, client,
page number) - and two content columns whose widths depend on the archetype. Column bodies are drawn
by kind: bullets, text, native charts (incl. waterfall), tables (with RAG cells), cards and KPI tiles.

Text never spills: every text box is sized with the measurement model in :mod:`layout_check`, font
sizes shrink to a floor, and only then is text truncated with an ellipsis (which is reported as an issue).
The text fitting and writing primitives are in :mod:`text_fit`; chart data and chart styling helpers in :mod:`charts`;
colours, fonts and coordinates in :mod:`theme`; PDF and thumbnails in :mod:`convert`.

Chart conventions for spec authors:
  * ``waterfall``: one series of signed deltas. A final total bar is added (labelled "Total") unless the
    last value already equals the sum of the others, in which case the last category is drawn as the total.
  * ``unit`` is shown in the chart caption. Specs carry unscaled values; large ones are rescaled for display
    (money from thousands, other units from millions), so 12,400,000 with unit "USD" is labelled 12.4 under "$M".
  * Strings are made XML-safe first (control characters from PDF text would otherwise crash python-pptx).
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from lxml import etree
from pptx import Presentation
from pptx.chart.chart import Chart
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION, XL_MARKER_STYLE, XL_TICK_MARK
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR
from pptx.oxml.ns import qn
from pptx.presentation import Presentation as PresentationT
from pptx.slide import Slide
from pptx.util import Pt

from rfp_engine.agent_2_strategy.stage_10_slides.schema import Bullet, Callout, Card, ChartSpec, Column, DeckSpec, SlideSpec, TableSpec
from rfp_engine.core.format import SYMBOLS, find_numbers
from rfp_engine.core.format import value as format_value

from .charts import (
    chart_area_fill,
    excel_number_format,
    format_number,
    hide_legend_entry,
    hide_point_label,
    nice_scale,
    no_fill,
    point_text,
    scale_chart,
    solid_fill,
    value_labels,
    waterfall_steps,
    wrap_categories,
)
from .convert import ConversionError, to_pdf_and_thumbs
from .layout_check import LINE_HEIGHT, SAFETY, Box, Para, Run, block_height_in, emu, fits, layout_issues, text_width_in
from .schema import RenderResult
from .text_fit import best_size, fit_paragraphs, lead_in_runs, letter_spacing, write_paras
from .theme import CALLOUT_STYLES, DEFAULT_THEME, Theme, rag_status, rgb

TABLE_MAX_ROWS = 12
MAX_CARDS = 6
MAX_TILES = 6
MAX_CHIPS = 6
CHIP_MAX_ROWS = 3
CHIP_INSET_IN = 0.1
FOOTNOTE_GROW_IN = 0.08  # stays clear of the chips, which end 0.16in above the footer
BULLET_INDENT_IN = 0.2
PANEL_INSET_IN = 0.22
CARD_INSET_IN = 0.18
CORNER_IN = 0.08
TILE_INSET_Y = 0.12
TABLE_CELL_MARGIN_X = 0.08
TABLE_CELL_MARGIN_Y = 0.05
CARRIER = "labels"  # zero-height series that carries custom value labels on stacked charts
VISUAL_KINDS = {"chart", "table", "cards", "kpi_tiles"}


CORE_PROPERTY_LIMIT = 255  # python-pptx refuses longer title/subject values


def clip_property(text: str, limit: int = CORE_PROPERTY_LIMIT) -> str:
    """Shorten text for a PPTX core property (title/subject), ending with an ellipsis when clipped."""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def render_deck(
    deck: DeckSpec,
    out_dir: Path,
    *,
    currency: str = "USD",
    thumbnails: bool = True,
    theme: Theme = DEFAULT_THEME,
) -> RenderResult:
    """Render ``deck`` to ``out_dir/deck.pptx`` (and, if ``thumbnails``, ``deck.pdf`` + ``thumbs/deck-NN.png``).

    ``currency`` is the RFP's ISO code: used to format numbers that arrive without a display string and to
    flag slides that show a different currency symbol. Issues combine renderer findings (truncation,
    malformed specs) with :func:`layout_issues` on the saved file. PDF/PNG conversion failures are reported
    as issues rather than raised; missing LibreOffice/poppler simply yields no PDF/thumbnails.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    deck = xml_safe_deck(deck)
    prs = _new_presentation(theme)
    issues: list[str] = []
    slides = sorted(deck.slides, key=lambda s: s.order)
    for number, spec in enumerate(slides, start=1):
        writer = _SlideWriter(prs, theme, deck, spec, number, currency)
        writer.render()
        issues += [f"slide {number} ({spec.id}): {msg}" for msg in writer.issues]
    pptx_path = out_dir / "deck.pptx"
    # File metadata only (slide text is untouched): PPTX core properties cap at 255 characters.
    prs.core_properties.title = clip_property(deck.title)
    prs.core_properties.subject = clip_property(f"{deck.client_name} - {deck.subtitle}")
    prs.save(str(pptx_path))
    issues += layout_issues(pptx_path)
    pdf_path, thumbs = None, []
    if thumbnails:
        try:
            pdf_path, thumbs = to_pdf_and_thumbs(pptx_path, out_dir)
        except ConversionError as exc:
            issues.append(f"conversion failed: {exc}")
    return RenderResult(pptx_path=pptx_path, pdf_path=pdf_path, thumb_paths=thumbs, issues=issues)


_XML_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")
_LINE_BREAKS = re.compile(r"[ \t]*[\r\n\t\v\f]+[ \t]*")
_MULTILINE_FIELDS = {"speaker_notes"}


def xml_safe_deck(deck: DeckSpec) -> DeckSpec:
    """Copy of ``deck`` whose strings are safe to write into OOXML.

    Text from PDF extraction or a model can carry control characters (form feeds, NULs) that lxml refuses,
    which would crash the render. They are removed; line breaks inside on-slide strings become spaces
    (slide text is laid out by the renderer, not by embedded newlines). Speaker notes keep their newlines.
    """

    def clean(value: object, key: str = "") -> object:
        if isinstance(value, str):
            text = value if key in _MULTILINE_FIELDS else _LINE_BREAKS.sub(" ", value)
            return _XML_INVALID.sub(" ", text)
        if isinstance(value, list):
            return [clean(v, key) for v in value]
        if isinstance(value, dict):
            return {k: clean(v, k) for k, v in value.items()}
        return value

    return DeckSpec.model_validate(clean(deck.model_dump()))


def _new_presentation(theme: Theme) -> PresentationT:
    prs = Presentation()
    prs.slide_width = emu(theme.geometry.slide_w)
    prs.slide_height = emu(theme.geometry.slide_h)
    return prs


# ----------------------------------------------------------------------------------------------------------
# Slide writer
# ----------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Ink:
    """Text colours for light (content) vs dark (cover) backgrounds."""

    heading: str
    body: str
    lead: str
    bullet: str
    panel: str


class _SlideWriter:
    """Draws one SlideSpec onto a new slide and collects issues found while doing so."""

    def __init__(self, prs: PresentationT, theme: Theme, deck: DeckSpec, spec: SlideSpec, number: int, currency: str) -> None:
        self.theme, self.deck, self.spec, self.number, self.currency = theme, deck, spec, number, currency
        self.slide: Slide = prs.slides.add_slide(prs.slide_layouts[6])
        self.issues: list[str] = []
        self.cover = spec.archetype == "title"
        pal = theme.palette
        self.ink = (
            _Ink(heading=pal.white, body=pal.white, lead=pal.white, bullet=pal.accent, panel=pal.navy_soft)
            if self.cover
            else _Ink(heading=pal.navy, body=pal.text, lead=pal.navy, bullet=pal.navy, panel=pal.panel)
        )

    # -- frame ---------------------------------------------------------------------------------------------

    def render(self) -> None:
        """Draw frame, both columns and speaker notes."""
        g = self.theme.geometry
        if self.cover:
            self.slide.background.fill.solid()
            self.slide.background.fill.fore_color.rgb = rgb(self.theme.palette.navy)
        self._section_tag()
        chips_top = self._chips()
        self._footer()
        bottom = (chips_top if chips_top is not None else g.footer_top) - g.content_footer_gap
        if self.cover:
            self._cover(bottom)
        else:
            self._title()
            self._content(g.content_top, bottom)
        self._notes()
        self._currency_check()

    def _section_tag(self) -> None:
        g, s = self.theme.geometry, self.theme.sizes
        text = (self.spec.section or "").upper()
        if not text:
            return
        box = Box(g.margin_x, g.tag_top, g.content_w * 0.7, g.tag_h)
        paras, cut = fit_paragraphs(lambda sz: [Para((Run(text, sz, True, self.theme.palette.accent),))], [s.tag], box.w * 0.9, box.h)
        self._note_cut(cut, "section tag")
        shape = self._textbox(box, paras, "frame:tag")
        letter_spacing(shape.text_frame, 100)

    def _title(self) -> None:
        g, s = self.theme.geometry, self.theme.sizes
        box = Box(g.margin_x, g.title_top, g.content_w, g.title_h)
        title = self.spec.action_title.strip().rstrip(".")
        sizes = [float(x) for x in range(int(s.title_max), int(s.title_min) - 1, -1)]
        paras, cut = fit_paragraphs(lambda sz: [Para((Run(title, sz, True, self.ink.heading),), line_spacing=0.95)], sizes, box.w, box.h)
        self._note_cut(cut, "action title (more than 2 lines at 18pt)")
        self._textbox(box, paras, "frame:title", anchor=MSO_ANCHOR.TOP)

    def _chips(self) -> float | None:
        """Draw callout chips above the footer; return the top of the chip block (None if no callouts)."""
        callouts = [c for c in self.spec.callouts if c.text.strip()]
        if not callouts:
            return None
        if len(callouts) > MAX_CHIPS:
            self.issues.append(f"{len(callouts) - MAX_CHIPS} callout(s) dropped (max {MAX_CHIPS})")
            callouts = callouts[:MAX_CHIPS]
        g = self.theme.geometry
        per_row = self._chips_per_row(callouts)
        rows = math.ceil(len(callouts) / per_row)
        top = g.footer_top - 0.16 - rows * g.chip_h - (rows - 1) * g.chip_gap
        for i, callout in enumerate(callouts):
            r, c = divmod(i, per_row)
            width = self._chip_width(min(per_row, len(callouts) - r * per_row))  # a short last row spans the width
            box = Box(g.margin_x + c * (width + g.chip_gap), top + r * (g.chip_h + g.chip_gap), width, g.chip_h)
            self._chip(callout, box, i + 1)
        return top

    def _chip_width(self, per_row: int) -> float:
        g = self.theme.geometry
        return (g.content_w - (per_row - 1) * g.chip_gap) / per_row

    def _chips_per_row(self, callouts: list[Callout]) -> int:
        """Most chips per row (up to the theme's) at which every callout fits untruncated, in at most 3 rows."""
        g = self.theme.geometry
        widest = min(len(callouts), g.chips_per_row)
        for per_row in range(widest, 0, -1):
            if math.ceil(len(callouts) / per_row) > CHIP_MAX_ROWS:
                break
            inner_w = self._chip_width(per_row) - 2 * CHIP_INSET_IN
            if all(fits(_chip_paras(c, self.theme.sizes.chip), inner_w, g.chip_h - 0.1) for c in callouts):
                return per_row
        return widest

    def _chip(self, callout: Callout, box: Box, idx: int) -> None:
        style = CALLOUT_STYLES[callout.kind]
        size = self.theme.sizes.chip
        inset = CHIP_INSET_IN
        paras, cut = fit_paragraphs(lambda sz: _chip_paras(callout, sz), [size], box.w - 2 * inset, box.h - 0.1)
        self._note_cut(cut, f"{callout.kind} callout")
        self._panel(box, paras, f"frame:chip{idx}", fill=style.fill, inset=inset, inset_y=0.05, anchor=MSO_ANCHOR.MIDDLE)

    def _footer(self) -> None:
        g, s, pal = self.theme.geometry, self.theme.sizes, self.theme.palette
        colour = pal.ice if self.cover else pal.faint
        right_w = 2.6
        page = Box(g.slide_w - g.margin_x - right_w, g.footer_top, right_w, g.footer_h)
        client = self.deck.client_name.strip()
        page_text = f"{client}   {self.number}" if client else str(self.number)
        page_paras, cut = fit_paragraphs(lambda sz: [Para((Run(page_text, sz, False, colour),), align="r")], [s.footer], page.w, page.h)
        self._note_cut(cut, "footer client name")
        self._textbox(page, page_paras, "frame:page", anchor=MSO_ANCHOR.BOTTOM)
        note = self.spec.footnote.strip()
        if not note:
            return
        # Source lines name several publishers and ids: allow a second line, growing upwards into the gap above.
        box = Box(g.margin_x, g.footer_top - FOOTNOTE_GROW_IN, g.content_w - right_w - 0.3, g.footer_h + FOOTNOTE_GROW_IN)
        paras, cut = fit_paragraphs(lambda sz: [Para((Run(note, sz, False, colour),), line_spacing=0.95)], [s.footer], box.w, box.h)
        self._note_cut(cut, "footnote")
        self._textbox(box, paras, "frame:footnote", anchor=MSO_ANCHOR.BOTTOM)

    # -- columns -------------------------------------------------------------------------------------------

    def _column_boxes(self, top: float, bottom: float) -> tuple[Box, Box]:
        g = self.theme.geometry
        usable = g.content_w - g.gutter
        left_w = round(usable * self.theme.split(self.spec.archetype), 3)
        left = Box(g.margin_x, top, left_w, bottom - top)
        right = Box(g.margin_x + left_w + g.gutter, top, usable - left_w, bottom - top)
        return left, right

    def _content(self, top: float, bottom: float) -> None:
        g = self.theme.geometry
        left, right = self._column_boxes(top, bottom)
        has_heading = bool(self.spec.left.heading.strip() or self.spec.right.heading.strip())
        body_top = top + (g.heading_h + g.heading_gap if has_heading else 0.0)
        for tag, col, box, other in (("L", self.spec.left, left, self.spec.right), ("R", self.spec.right, right, self.spec.left)):
            if col.heading.strip():
                self._heading(tag, col.heading, Box(box.x, top, box.w, g.heading_h))
            body = Box(box.x, body_top, box.w, box.bottom - body_top)
            self._body(tag, col, body, panel=other.kind in VISUAL_KINDS and col.kind in ("bullets", "text"))

    def _heading(self, tag: str, text: str, box: Box) -> None:
        s = self.theme.sizes
        sizes = [float(x) for x in range(int(s.heading), int(s.heading_min) - 1, -1)]
        paras, cut = fit_paragraphs(lambda sz: [Para((Run(text.strip(), sz, True, self.ink.heading),))], sizes, box.w, box.h)
        self._note_cut(cut, f"{tag} column heading")
        self._textbox(box, paras, f"{tag}:heading", anchor=MSO_ANCHOR.BOTTOM)

    def _body(self, tag: str, col: Column, box: Box, *, panel: bool) -> None:
        if box.h < 0.5:
            self.issues.append(f"{tag} column has no vertical room ({box.h:.2f}in)")
            return
        drawers: dict[str, Callable[[str, Column, Box], None]] = {
            "chart": self._chart,
            "table": self._table,
            "cards": self._cards,
            "kpi_tiles": self._kpi_tiles,
        }
        if col.kind in drawers:
            drawers[col.kind](tag, col, box)
        else:
            self._text_column(tag, col, box, bullets=col.kind == "bullets", panel=panel)

    def _body_sizes(self) -> list[float]:
        """Body font sizes to try, largest first: preferred range, then down to the hard floor."""
        s = self.theme.sizes
        return [float(z) for z in range(int(s.body_max), int(s.hard_min) - 1, -1)]

    def _text_column(self, tag: str, col: Column, box: Box, *, bullets: bool, panel: bool) -> None:
        items = [b.text.strip() for b in col.bullets if b.text.strip()]
        if not items:
            self.issues.append(f"{tag} column ({col.kind}) has no text")
            return
        inset = PANEL_INSET_IN if panel else 0.0
        indent = BULLET_INDENT_IN if bullets else 0.0

        def build(sz: float) -> list[Para]:
            gap = sz * (0.55 if bullets else 0.7)
            return [Para(lead_in_runs(t, sz, self.ink.lead, self.ink.body), space_after=gap, indent=indent, bullet=bullets) for t in items]

        paras, cut = fit_paragraphs(build, self._body_sizes(), box.w - 2 * inset, box.h - 2 * inset)
        self._note_cut(cut, f"{tag} column text")
        if panel:
            height = min(box.h, block_height_in(paras, box.w - 2 * inset) + 2 * inset + 0.1)
            self._panel(Box(box.x, box.y, box.w, height), paras, f"{tag}:panel", fill=self.ink.panel, inset=inset)
        else:
            self._textbox(box, paras, f"{tag}:{col.kind}")

    # -- cover ---------------------------------------------------------------------------------------------

    def _cover(self, bottom: float) -> None:
        g, s, pal = self.theme.geometry, self.theme.sizes, self.theme.palette
        top = g.title_top + 0.3
        left, right = self._column_boxes(top, bottom)
        if self.spec.left.kind not in ("bullets", "text"):
            self.issues.append(f"cover left column kind '{self.spec.left.kind}' ignored; only bullets/text are shown")
        action = self.spec.action_title.strip().rstrip(".")
        show_action = bool(action) and _norm(action) != _norm(self.deck.title)
        shown = {_norm(t) for t in (self.deck.title, self.deck.subtitle, self.deck.client_name, action if show_action else "")}
        meta = [b.text.strip() for b in self.spec.left.bullets if b.text.strip() and _norm(b.text) not in shown]  # no repeats

        def build(sz: float) -> list[Para]:
            client = self.deck.client_name.strip().upper()
            paras = [Para((Run(client, 14, True, pal.accent),), space_after=10)] if client else []
            paras.append(Para((Run(self.deck.title, sz, True, pal.white),), space_after=12, line_spacing=0.92))
            if self.deck.subtitle.strip():
                paras.append(Para((Run(self.deck.subtitle, 18, False, pal.ice),), space_after=6))
            if show_action:
                paras.append(Para((Run(action, 16, True, pal.white),), space_before=24, space_after=6))
            paras += [Para((Run(m, 12, False, pal.ice),), space_before=4) for m in meta]
            return paras

        sizes = [float(x) for x in range(int(s.cover_title_max), int(s.cover_title_min) - 1, -2)]
        paras, cut = fit_paragraphs(build, sizes, left.w - 0.3, left.h)
        self._note_cut(cut, "cover title block")
        shape = self._textbox(left, paras, "L:cover", anchor=MSO_ANCHOR.MIDDLE)
        if self.deck.client_name.strip():
            letter_spacing(shape.text_frame, 150, first_only=True)  # tracked caps for the client line
        self._cover_right(right)

    def _cover_right(self, box: Box) -> None:
        col = self.spec.right
        if col.kind not in ("bullets", "text"):
            if col.heading.strip():
                self._heading("R", col.heading, Box(box.x, box.y, box.w, self.theme.geometry.heading_h))
            g = self.theme.geometry
            self._body("R", col, Box(box.x, box.y + g.heading_h + g.heading_gap, box.w, box.h - g.heading_h - g.heading_gap), panel=False)
            return
        items = [b.text.strip() for b in col.bullets if b.text.strip()]
        bullets = col.kind == "bullets"
        inset = 0.35

        def build(sz: float) -> list[Para]:
            head = [Para((Run(col.heading.strip(), sz + 2, True, self.ink.heading),), space_after=sz * 0.9)] if col.heading.strip() else []
            return head + [
                Para(
                    lead_in_runs(t, sz, self.ink.lead, self.ink.body),
                    space_after=sz * 0.6,
                    indent=BULLET_INDENT_IN if bullets else 0.0,
                    bullet=bullets,
                )
                for t in items
            ]

        paras, cut = fit_paragraphs(build, self._body_sizes(), box.w - 2 * inset, box.h - 2 * inset)
        self._note_cut(cut, "cover right panel")
        self._panel(box, paras, "R:panel", fill=self.ink.panel, inset=inset, anchor=MSO_ANCHOR.MIDDLE)

    # -- kpi tiles -----------------------------------------------------------------------------------------

    def _kpi_tiles(self, tag: str, col: Column, box: Box) -> None:
        bullets = [b for b in col.bullets if b.text.strip() or b.numbers]  # a bare NumberRef is still a tile
        if not bullets:
            self.issues.append(f"{tag} kpi_tiles column has no bullets")
            return
        if len(bullets) > MAX_TILES:
            self.issues.append(f"{tag} kpi_tiles: {len(bullets) - MAX_TILES} tile(s) dropped (max {MAX_TILES})")
            bullets = bullets[:MAX_TILES]
        cells = _grid(len(bullets), box, self.theme.geometry.block_gap, target_aspect=2.5, max_cell_h=1.9)
        inner_w, inner_h = cells[0].w - 2 * CARD_INSET_IN, cells[0].h - 2 * TILE_INSET_Y
        parts = [kpi_parts(b, self.currency) for b in bullets]
        widest = max((n for n, _ in parts), key=lambda n: text_width_in(n, 10, True))  # numbers share one size
        builders = [self._tile_builder(number, label, widest, inner_w) for number, label in parts]
        steps = [float(i) for i in range(len(self.theme.sizes.kpi_steps))]
        step = max(best_size(b, steps, inner_w, inner_h) for b in builders)  # one scale for the whole group
        for i, (build, cell) in enumerate(zip(builders, cells), start=1):
            paras, cut = fit_paragraphs(build, [z for z in steps if z >= step], inner_w, inner_h)
            self._note_cut(cut, f"{tag} KPI tile {i}")
            self._panel(cell, paras, f"{tag}:tile{i}", fill=self.theme.palette.panel, inset=CARD_INSET_IN, inset_y=TILE_INSET_Y)

    def _tile_builder(self, number: str, label: str, widest: str, inner_w: float) -> Callable[[float], list[Para]]:
        """Tile paragraphs for a step index into ``Sizes.kpi_steps``; numbers shrink until ``widest`` fits the tile."""
        pal, tile_steps = self.theme.palette, self.theme.sizes.kpi_steps

        def build(step: float) -> list[Para]:
            num_size, label_size = tile_steps[int(step)]
            while num_size > tile_steps[-1][0] and text_width_in(widest, num_size, True) > inner_w * 0.95:
                num_size -= 2
            paras = [Para((Run(number, num_size, True, pal.navy),), space_after=3, line_spacing=0.9)]
            return paras + ([Para((Run(label, label_size, False, pal.muted),))] if label else [])

        return build

    # -- cards ---------------------------------------------------------------------------------------------

    def _cards(self, tag: str, col: Column, box: Box) -> None:
        cards = [c for c in col.cards if (c.title + c.body).strip()]
        if not cards:
            self.issues.append(f"{tag} cards column has no cards")
            return
        if len(cards) > MAX_CARDS:
            self.issues.append(f"{tag} cards: {len(cards) - MAX_CARDS} card(s) dropped (max {MAX_CARDS})")
            cards = cards[:MAX_CARDS]
        cells = _grid(len(cards), box, self.theme.geometry.block_gap, target_aspect=1.4, max_cell_h=box.h)
        inner_w, inner_h = cells[0].w - 2 * CARD_INSET_IN, cells[0].h - 2 * CARD_INSET_IN
        builders = [self._card_builder(c) for c in cards]
        sizes = (15.0, 14.0, 13.0, 12.0, 11.0, 10.0)
        size = min(best_size(b, sizes, inner_w, inner_h) for b in builders)  # one size for the whole group
        need = max(block_height_in(b(size), inner_w) for b in builders) + 2 * CARD_INSET_IN + 0.15
        cells = _shrink_rows(cells, box.y, min(cells[0].h, need), self.theme.geometry.block_gap)  # no empty card bottoms
        for i, (build, cell) in enumerate(zip(builders, cells), start=1):
            paras, cut = fit_paragraphs(build, [z for z in sizes if z <= size], inner_w, cell.h - 2 * CARD_INSET_IN)
            self._note_cut(cut, f"{tag} card {i}")
            self._panel(cell, paras, f"{tag}:card{i}", fill=self.theme.palette.panel, inset=CARD_INSET_IN)

    def _card_builder(self, card: Card) -> Callable[[float], list[Para]]:
        pal = self.theme.palette

        def build(sz: float) -> list[Para]:
            paras = []
            if card.tag.strip():
                paras.append(Para((Run(card.tag.strip().upper(), max(sz - 3, 10), True, pal.accent),), space_after=4))
            if card.title.strip():
                paras.append(Para((Run(card.title.strip(), sz + 2, True, pal.navy),), space_after=sz * 0.4, line_spacing=0.95))
            if card.body.strip():
                paras.append(Para(lead_in_runs(card.body.strip(), sz, pal.navy, pal.text)))
            return paras

        return build

    # -- tables --------------------------------------------------------------------------------------------

    def _table(self, tag: str, col: Column, box: Box) -> None:
        spec = col.table
        if spec is None or not (spec.headers or spec.rows):
            self.issues.append(f"{tag} table column has no table")
            return
        grid = self._table_grid(tag, spec)
        if not grid[0]:
            self.issues.append(f"{tag} table has no columns")
            return
        rag = spec.rag_column if 0 <= spec.rag_column < len(grid[0]) else -1
        if spec.rag_column >= len(grid[0]):
            self.issues.append(f"{tag} table rag_column {spec.rag_column} out of range")
        size, widths, heights, grid = self._fit_table(tag, grid, rag, box)
        frame = self.slide.shapes.add_table(len(grid), len(widths), emu(box.x), emu(box.y), emu(box.w), emu(sum(heights)))
        frame.name = f"{tag}:table"
        table = frame.table
        table.first_row, table.horz_banding, table.vert_banding = True, False, False
        for j, w in enumerate(widths):
            table.columns[j].width = emu(w)
        for i, h in enumerate(heights):
            table.rows[i].height = emu(h)
        for i, row in enumerate(grid):
            for j, text in enumerate(row):
                self._table_cell(table.cell(i, j), text, i, j, size, rag)

    def _table_grid(self, tag: str, spec: TableSpec) -> list[list[str]]:
        ncols = max([len(spec.headers)] + [len(r) for r in spec.rows])
        rows = spec.rows
        if len(rows) > TABLE_MAX_ROWS:
            self.issues.append(f"{tag} table: {len(rows) - TABLE_MAX_ROWS} row(s) dropped (max {TABLE_MAX_ROWS})")
            rows = rows[:TABLE_MAX_ROWS]
        if any(len(r) != ncols for r in rows) or (spec.headers and len(spec.headers) != ncols):
            self.issues.append(f"{tag} table rows have uneven cell counts; padded to {ncols}")
        header = [spec.headers[j] if j < len(spec.headers) else "" for j in range(ncols)]
        return [header] + [[(r[j] if j < len(r) else "") for j in range(ncols)] for r in rows]

    def _fit_table(self, tag: str, grid: list[list[str]], rag: int, box: Box) -> tuple[float, list[float], list[float], list[list[str]]]:
        """Pick a font size: largest (>= 12pt) that fits with one-line cells, else largest (<= 12pt) that fits wrapped
        (at each wrapped size, roomy rows first, then compact rows without the extra breathing room).

        If nothing fits at 10pt with compact rows, the longest cells are truncated with an ellipsis.
        """
        n = len(grid)
        start = 14 if n <= 6 else 13 if n <= 8 else 12 if n <= 10 else 11
        attempts = [(float(z), True, True) for z in range(start, 11, -1)]
        attempts += [(float(z), False, roomy) for z in range(min(start, 12), 9, -1) for roomy in (True, False)]
        for size, one_line, roomy in attempts:
            widths = self._table_widths(grid, size, rag, box.w)
            if one_line and sum(self._width_bounds(grid, size, rag)[0]) > box.w:
                continue
            heights = self._row_heights(grid, widths, size, rag, roomy=roomy)
            if sum(heights) <= box.h:
                return size, widths, heights, grid
        size, grid = 10.0, [list(r) for r in grid]
        header_h = self._row_heights(grid[:1], self._table_widths(grid, size, rag, box.w), size, rag, roomy=False)[0]
        capacity = max(1, int((box.h - header_h) // self._row_floor(size, roomy=False)))  # rows that fit even on one line each
        dropped = max(0, len(grid) - 1 - capacity)
        grid = grid[: len(grid) - dropped]
        while True:
            widths = self._table_widths(grid, size, rag, box.w)
            heights = self._row_heights(grid, widths, size, rag, roomy=False)
            if sum(heights) <= box.h or not _shorten_longest_cell(grid):
                if sum(heights) <= box.h or len(grid) <= 2:
                    break
                grid.pop()  # even one-word cells do not fit: drop rows from the bottom
                dropped += 1
        self.issues.append(f"{tag} table text truncated to fit" + (f"; {dropped} more row(s) dropped" if dropped else ""))
        return size, widths, heights, grid

    def _width_bounds(self, grid: list[list[str]], size: float, rag: int) -> tuple[list[float], list[float]]:
        """Per column: width that keeps every cell on one line, and width of its longest unbreakable word."""
        pad = 2 * TABLE_CELL_MARGIN_X + 0.04
        natural, minimum = [], []
        for j in range(len(grid[0])):
            paras = [self._cell_para(row[j], size, i, j, rag) for i, row in enumerate(grid)]
            natural.append(max(text_width_in(p.text, size, p.runs[0].bold) for p in paras) / SAFETY + pad)
            minimum.append(max(text_width_in(w, size, p.runs[0].bold) for p in paras for w in p.text.split() or [""]) / SAFETY + pad)
        return natural, minimum

    def _table_widths(self, grid: list[list[str]], size: float, rag: int, total_w: float) -> list[float]:
        """Give each column its one-line width if possible; never narrower than its longest word."""
        natural, minimum = self._width_bounds(grid, size, rag)
        if sum(natural) <= total_w:
            return [w + (total_w - sum(natural)) * w / sum(natural) for w in natural]
        slack = [n - m for n, m in zip(natural, minimum)]
        if sum(minimum) <= total_w and sum(slack) > 0:
            return [m + (total_w - sum(minimum)) * sl / sum(slack) for m, sl in zip(minimum, slack)]
        return [total_w * m / sum(minimum) for m in minimum]

    @staticmethod
    def _row_floor(size: float, *, roomy: bool = True) -> float:
        """Minimum row height: one line plus cell margins, plus breathing room when ``roomy``."""
        return size * LINE_HEIGHT / 72 + 2 * TABLE_CELL_MARGIN_Y + (0.12 if roomy else 0.02)

    def _row_heights(self, grid: list[list[str]], widths: list[float], size: float, rag: int, *, roomy: bool = True) -> list[float]:
        floor = self._row_floor(size, roomy=roomy)
        heights = []
        for i, row in enumerate(grid):
            need = max(
                block_height_in([self._cell_para(t, size, i, j, rag)], w - 2 * TABLE_CELL_MARGIN_X)
                for j, (t, w) in enumerate(zip(row, widths))
            )
            heights.append(max(need + 2 * TABLE_CELL_MARGIN_Y + 0.02, floor))
        return heights

    def _cell_para(self, text: str, size: float, i: int, j: int, rag: int) -> Para:
        pal = self.theme.palette
        if i == 0:
            return Para((Run(text, size, True, pal.white),))
        if j == rag and rag_status(text):
            return Para((Run(text, size, True, pal.white),), align="c")
        if j == 0:
            return Para((Run(text, size, True, pal.navy),))
        return Para((Run(text, size, False, pal.text),))

    def _table_cell(self, cell, text: str, i: int, j: int, size: float, rag: int) -> None:
        pal = self.theme.palette
        status = rag_status(text) if (i > 0 and j == rag) else None
        fill = pal.navy if i == 0 else pal.rag_fill(status) if status else (pal.zebra if i % 2 == 0 else pal.white)
        cell.fill.solid()
        cell.fill.fore_color.rgb = rgb(fill)
        cell.margin_left = cell.margin_right = emu(TABLE_CELL_MARGIN_X)
        cell.margin_top = cell.margin_bottom = emu(TABLE_CELL_MARGIN_Y)
        cell.vertical_anchor = MSO_ANCHOR.MIDDLE
        write_paras(cell.text_frame, [self._cell_para(text, size, i, j, rag)], self.theme, pal.navy)
        _cell_borders(cell, pal.white)

    # -- charts --------------------------------------------------------------------------------------------

    def _chart(self, tag: str, col: Column, box: Box) -> None:
        spec = col.chart
        if spec is None or not spec.categories or not spec.series:
            self.issues.append(f"{tag} chart column has no chart data")
            return
        spec = scale_chart(self._clean_chart(tag, spec), self.currency)
        pal = self.theme.palette
        caption = ", ".join(x for x in (spec.title.strip(), spec.unit.strip()) if x)
        top = box.y
        if caption:
            cap_box = Box(box.x, box.y, box.w, 0.3)
            paras, cut = fit_paragraphs(
                lambda sz: [Para((Run(caption, sz, False, pal.ice if self.cover else pal.muted),))],
                [self.theme.sizes.caption, self.theme.sizes.caption - 1],
                cap_box.w,
                cap_box.h,
            )
            self._note_cut(cut, f"{tag} chart caption")
            self._textbox(cap_box, paras, f"{tag}:caption")
            top += 0.38
        frame = Box(box.x, top, box.w, box.bottom - top)
        builders = {"waterfall": self._waterfall, "line": self._line_chart}
        chart = builders.get(spec.type, self._bar_chart)(spec, frame, tag)
        self._style_chart(chart)
        if self.cover:  # charts are designed for a light background: give them a white card on the dark cover
            chart_area_fill(chart, pal.white)

    def _clean_chart(self, tag: str, spec: ChartSpec) -> ChartSpec:
        n = len(spec.categories)
        series = []
        for s in spec.series:
            if len(s.values) != n:
                self.issues.append(f"{tag} chart series '{s.name}' has {len(s.values)} values for {n} categories; padded/trimmed")
            series.append(s.model_copy(update={"values": (list(s.values) + [0.0] * n)[:n]}))
        return spec.model_copy(update={"series": series})

    def _add_chart(self, chart_type: XL_CHART_TYPE, data: CategoryChartData, box: Box, tag: str) -> Chart:
        gf = self.slide.shapes.add_chart(chart_type, emu(box.x), emu(box.y), emu(box.w), emu(box.h), data)
        gf.name = f"{tag}:chart"
        return gf.chart

    def _bar_chart(self, spec: ChartSpec, box: Box, tag: str) -> Chart:
        kinds = {
            "bar": XL_CHART_TYPE.BAR_CLUSTERED,
            "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
            "stacked_column": XL_CHART_TYPE.COLUMN_STACKED,
        }
        stacked = spec.type == "stacked_column"
        totals = [sum(vals) for vals in zip(*(s.values for s in spec.series))]
        data = CategoryChartData()
        horizontal = spec.type == "bar"  # bar labels sit left of the bars and have room
        data.categories = spec.categories if horizontal else wrap_categories(spec.categories, box.w, self.theme.sizes.chart)
        for s in spec.series:
            data.add_series(s.name, s.values)
        if stacked:
            data.add_series(CARRIER, [0.0] * len(spec.categories))
        chart = self._add_chart(kinds[spec.type], data, box, tag)
        pal = self.theme.palette
        plot = chart.plots[0]
        plot.gap_width = 60 if stacked else 70
        plot.overlap = 100 if stacked else (-10 if len(spec.series) > 1 else 0)
        fmt = excel_number_format([v for s in spec.series for v in s.values])
        for i, series in enumerate(list(plot.series)[: len(spec.series)]):
            colour = pal.series[i % len(pal.series)]
            solid_fill(series, colour)
            if not stacked:
                value_labels(series, fmt, XL_LABEL_POSITION.OUTSIDE_END, pal.text, self.theme)
                continue
            value_labels(series, fmt, XL_LABEL_POSITION.CENTER, pal.text if colour == pal.steel_light else pal.white, self.theme)
            for k, v in enumerate(spec.series[i].values):
                if abs(v) < 0.07 * max(map(abs, totals), default=0) or v == 0:
                    hide_point_label(series, k)  # segment too thin to hold its label
        if stacked:
            carrier = plot.series[len(spec.series)]
            no_fill(carrier)
            for k, total in enumerate(totals):
                point_text(carrier.points[k], format_number(total, fmt), pal.text, self.theme)
        if horizontal:
            chart.category_axis.reverse_order = True
        chart.value_axis.visible = False
        chart.value_axis.has_major_gridlines = False
        return chart

    def _line_chart(self, spec: ChartSpec, box: Box, tag: str) -> Chart:
        data = CategoryChartData()
        data.categories = wrap_categories(spec.categories, box.w, self.theme.sizes.chart)
        for s in spec.series:
            data.add_series(s.name, s.values)
        chart = self._add_chart(XL_CHART_TYPE.LINE_MARKERS, data, box, tag)
        pal = self.theme.palette
        values = [v for s in spec.series for v in s.values]
        fmt = excel_number_format(values)
        last = len(spec.categories) - 1
        ends = [s.values[last] for s in spec.series]
        for i, series in enumerate(chart.plots[0].series):
            colour = pal.series[i % len(pal.series)]
            series.smooth = False
            series.format.line.color.rgb = rgb(colour)
            series.format.line.width = Pt(2.5)
            series.marker.style = XL_MARKER_STYLE.CIRCLE
            series.marker.size = 7
            series.marker.format.fill.solid()
            series.marker.format.fill.fore_color.rgb = rgb(colour)
            series.marker.format.line.color.rgb = rgb(colour)
            below = len(ends) > 1 and ends[i] < max(ends)  # lower line labels below its last point
            position = XL_LABEL_POSITION.BELOW if below else XL_LABEL_POSITION.ABOVE
            point_text(series.points[last], format_number(ends[i], fmt), colour, self.theme, position=position)
        axis = chart.value_axis
        lo, hi, step = nice_scale(min(values), max(values))
        axis.minimum_scale, axis.maximum_scale, axis.major_unit = lo, hi, step
        axis.has_major_gridlines = True
        axis.major_gridlines.format.line.color.rgb = rgb(pal.rule)
        axis.major_gridlines.format.line.width = Pt(0.75)
        axis.format.line.fill.background()
        axis.major_tick_mark = XL_TICK_MARK.NONE
        axis.tick_labels.number_format = "#,##0" if all(float(v).is_integer() for v in (lo, step)) else fmt
        axis.tick_labels.number_format_is_linked = False
        axis.tick_labels.font.size = Pt(self.theme.sizes.chart)
        axis.tick_labels.font.color.rgb = rgb(pal.muted)
        return chart

    def _waterfall(self, spec: ChartSpec, box: Box, tag: str) -> Chart:
        steps = waterfall_steps(spec.categories, spec.series[0].values)
        if len(spec.series) > 1:
            self.issues.append(f"{tag} waterfall uses only the first series ('{spec.series[0].name}')")
        if any(b is not None and b < 0 for b in steps.base):
            self.issues.append(f"{tag} waterfall dips below zero; bars below the axis are approximate")
        data = CategoryChartData()
        data.categories = wrap_categories(steps.categories, box.w, self.theme.sizes.chart)
        for name, values in (
            ("base", steps.base),
            ("increase", steps.up),
            ("decrease", steps.down),
            ("total", steps.total),
            (CARRIER, steps.carrier),
        ):
            data.add_series(name, values)
        chart = self._add_chart(XL_CHART_TYPE.COLUMN_STACKED, data, box, tag)
        plot = chart.plots[0]
        plot.gap_width, plot.overlap = 45, 100
        pal = self.theme.palette
        base, up, down, total, carrier = plot.series
        no_fill(base)
        no_fill(carrier)
        solid_fill(up, pal.steel)
        solid_fill(down, pal.negative)
        solid_fill(total, pal.navy)
        fmt = excel_number_format(spec.series[0].values)
        for i, text in enumerate(steps.labels(fmt_number=lambda v: format_number(v, fmt))):
            point_text(carrier.points[i], text, pal.text, self.theme)
        chart.value_axis.visible = False
        chart.value_axis.has_major_gridlines = False
        return chart

    def _style_chart(self, chart: Chart) -> None:
        pal, s = self.theme.palette, self.theme.sizes
        chart.font.name = self.theme.font
        chart.font.size = Pt(s.chart)
        chart.font.color.rgb = rgb(pal.muted)
        chart.has_title = False
        names = [sr.name for sr in chart.plots[0].series]
        chart.has_legend = len([n for n in names if n != CARRIER]) > 1 and names[0] != "base"
        if chart.has_legend:
            chart.legend.position = XL_LEGEND_POSITION.BOTTOM
            chart.legend.include_in_layout = False
            chart.legend.font.size = Pt(s.chart)
            chart.legend.font.color.rgb = rgb(pal.muted)
            if CARRIER in names:
                hide_legend_entry(chart, names.index(CARRIER))
        axis = chart.category_axis
        axis.major_tick_mark = XL_TICK_MARK.NONE
        axis.has_major_gridlines = False
        axis.format.line.color.rgb = rgb(pal.rule)
        axis.tick_labels.font.size = Pt(s.chart)
        axis.tick_labels.font.color.rgb = rgb(pal.muted)

    # -- notes and checks ----------------------------------------------------------------------------------

    def _notes(self) -> None:
        spec = self.spec
        lines = [spec.speaker_notes.strip(), "", "---"]
        for label, ids in (("Requirements", spec.requirement_ids), ("Claims", spec.claim_ids), ("Evidence", spec.evidence_ids)):
            if ids:
                lines.append(f"{label}: {', '.join(ids)}")
        charts = [c.chart.data_source for c in (spec.left, spec.right) if c.chart and c.chart.data_source]
        if charts:
            lines.append(f"Chart data: {', '.join(charts)}")
        numbers = [f"{n.display} = {n.source}" for c in (spec.left, spec.right) for b in c.bullets for n in b.numbers]
        if numbers:
            lines.append(f"Numbers: {'; '.join(numbers)}")
        self.slide.notes_slide.notes_text_frame.text = "\n".join(lines).strip()

    def _currency_check(self) -> None:
        own = SYMBOLS.get(self.currency.upper(), "")[-1:]
        foreign = {sym[-1] for sym in SYMBOLS.values() if len(sym) == 1} - {own}
        shown = "".join(slide_texts(self.spec))
        found = sorted(sym for sym in foreign if sym in shown)
        if found:
            self.issues.append(f"shows currency symbol(s) {' '.join(found)} but the deck currency is {self.currency}")

    def _note_cut(self, cut: bool, what: str) -> None:
        if cut:
            self.issues.append(f"{what} truncated to fit")

    # -- shape helpers -------------------------------------------------------------------------------------

    def _textbox(self, box: Box, paras: list[Para], name: str, anchor: MSO_ANCHOR = MSO_ANCHOR.TOP):
        shape = self.slide.shapes.add_textbox(emu(box.x), emu(box.y), emu(box.w), emu(box.h))
        shape.name = name
        tf = shape.text_frame
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        tf.vertical_anchor = anchor
        write_paras(tf, paras, self.theme, self.ink.bullet)
        return shape

    def _panel(
        self,
        box: Box,
        paras: list[Para],
        name: str,
        *,
        fill: str,
        inset: float,
        inset_y: float | None = None,
        anchor: MSO_ANCHOR = MSO_ANCHOR.TOP,
    ):
        shape = self.slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, emu(box.x), emu(box.y), emu(box.w), emu(box.h))
        shape.name = name
        shape.adjustments[0] = min(0.5, CORNER_IN / min(box.w, box.h))
        shape.fill.solid()
        shape.fill.fore_color.rgb = rgb(fill)
        shape.line.fill.background()
        style = shape._element.find(qn("p:style"))
        if style is not None:  # the default style adds a shadow and theme text colours
            shape._element.remove(style)
        tf = shape.text_frame
        tf.margin_left = tf.margin_right = emu(inset)
        tf.margin_top = tf.margin_bottom = emu(inset if inset_y is None else inset_y)
        tf.vertical_anchor = anchor
        write_paras(tf, paras, self.theme, self.ink.bullet)
        return shape


# ----------------------------------------------------------------------------------------------------------
# Pure helpers (unit-testable)
# ----------------------------------------------------------------------------------------------------------


def _chip_paras(callout: Callout, size: float) -> list[Para]:
    """One callout chip: bold caps label (e.g. 'ASSUMPTION') followed by the callout text."""
    style = CALLOUT_STYLES[callout.kind]
    return [Para((Run(style.label, size, True, style.text), Run("   " + callout.text.strip(), size, False, style.text)))]


def kpi_parts(bullet: Bullet, currency: str) -> tuple[str, str]:
    """Split a bullet into (big number, label) for a KPI tile.

    The number is ``bullet.numbers[0].display`` (formatted from its value if display is empty) and the label
    is the bullet text without that number. Without a NumberRef, the first money / % / pts / x figure in the
    text is the number, and failing that its first token.
    """
    text = bullet.text.strip()
    if bullet.numbers:
        ref = bullet.numbers[0]
        number = ref.display.strip() or format_value(ref.value, ref.unit, currency)
    else:
        found = find_numbers(text)
        number = found[0][0] if found else text.partition(" ")[0]
    label = re.sub(rf"(?<!\w){re.escape(number)}(?!\w)", " ", text, count=1)
    return number, " ".join(label.split()).strip(" :-–—·,")


def slide_texts(spec: SlideSpec) -> list[str]:
    """Every string a slide shows (used for symbol checks)."""
    texts = [spec.action_title, spec.section, spec.footnote] + [c.text for c in spec.callouts]
    for col in (spec.left, spec.right):
        texts.append(col.heading)
        texts += [b.text for b in col.bullets] + [b.numbers[0].display for b in col.bullets if b.numbers]
        texts += [f"{c.title} {c.tag} {c.body}" for c in col.cards]
        if col.table:
            texts += col.table.headers + [cell for row in col.table.rows for cell in row]
        if col.chart:
            texts += [col.chart.title, col.chart.unit]
    return texts


def _norm(text: str) -> str:
    """Case- and punctuation-insensitive form of a string, for spotting repeated cover lines."""
    return " ".join(re.sub(r"[^\w]+", " ", text.lower()).split())


def _grid(n: int, box: Box, gap: float, *, target_aspect: float, max_cell_h: float) -> list[Box]:
    """Lay out ``n`` equal cells in ``box``, choosing the column count whose cells are closest to ``target_aspect``."""
    best: tuple[float, int] | None = None
    candidates = [c for c in range(1, min(n, 3) + 1) if n % c == 0] if n < 5 else [2, 3]  # no orphan cells
    for cols in candidates:
        rows = math.ceil(n / cols)
        w = (box.w - (cols - 1) * gap) / cols
        h = (box.h - (rows - 1) * gap) / rows
        score = abs(math.log(max(w, 0.1) / max(min(h, max_cell_h), 0.1) / target_aspect))
        if best is None or score < best[0]:
            best = (score, cols)
    cols = best[1] if best else 1
    rows = math.ceil(n / cols)
    w = (box.w - (cols - 1) * gap) / cols
    h = min((box.h - (rows - 1) * gap) / rows, max_cell_h)
    return [Box(box.x + (i % cols) * (w + gap), box.y + (i // cols) * (h + gap), w, h) for i in range(n)]


def _shorten_longest_cell(grid: list[list[str]]) -> bool:
    """Cut the longest multi-word body cell to ~80% of its words (+ ellipsis). False if no cell can shrink."""
    cells = [(i, j) for i in range(1, len(grid)) for j in range(len(grid[i])) if len(grid[i][j].rstrip("…").split()) > 1]
    if not cells:
        return False
    i, j = max(cells, key=lambda ij: len(grid[ij[0]][ij[1]]))
    words = grid[i][j].rstrip("…").split()
    grid[i][j] = " ".join(words[: min(len(words) - 1, max(1, int(len(words) * 0.8)))]).rstrip(",;:") + "…"
    return True


def _shrink_rows(cells: list[Box], top: float, height: float, gap: float) -> list[Box]:
    """Re-stack grid cells (same columns and widths) with a new, uniform row height."""
    pitch = cells[0].h + gap
    return [Box(c.x, top + round((c.y - top) / pitch) * (height + gap), c.w, height) for c in cells]


def _cell_borders(cell, colour: str) -> None:
    tcpr = cell._tc.get_or_add_tcPr()
    for tag in ("a:lnL", "a:lnR", "a:lnT", "a:lnB"):
        for old in tcpr.findall(qn(tag)):
            tcpr.remove(old)
    for i, tag in enumerate(("a:lnL", "a:lnR", "a:lnT", "a:lnB")):
        ln = etree.Element(qn(tag), w=str(Pt(1.5)), cap="flat", cmpd="sng")
        solid = etree.SubElement(ln, qn("a:solidFill"))
        etree.SubElement(solid, qn("a:srgbClr")).set("val", colour)
        tcpr.insert(i, ln)
