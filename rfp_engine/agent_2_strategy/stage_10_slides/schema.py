"""Stage 10 schemas: the full slide specs (columns, bullets, charts, tables, cards, callouts)."""

from __future__ import annotations

from typing import Literal

from rfp_engine.agent_2_strategy.stage_09_ghost_deck.schema import Archetype
from rfp_engine.core.schemas.common import NumberRef, Strict

# ---- LLM reply (internal to this stage) ----


class SlideBatch(Strict):
    """LLM output unit: a few slides per call to stay within structured-output limits."""

    slides: list[SlideSpec]


# ---- Output (handed to other stages) ----


class Bullet(Strict):
    text: str
    claim_ids: list[str]
    numbers: list[NumberRef]


class Series(Strict):
    name: str
    values: list[float]


class ChartSpec(Strict):
    type: Literal["bar", "column", "stacked_column", "waterfall", "line"]
    title: str
    categories: list[str]
    series: list[Series]
    unit: str  # axis label, e.g. "$M"
    data_source: str  # CALC:... or EV-... - the renderer and QA check this


class TableSpec(Strict):
    headers: list[str]
    rows: list[list[str]]
    rag_column: int  # index of a column holding R/A/G values (-1 for none)


class Card(Strict):
    title: str
    body: str
    tag: str  # e.g. "Quick win · M1-6"


class Column(Strict):
    kind: Literal["bullets", "chart", "table", "cards", "kpi_tiles", "text"]
    heading: str
    bullets: list[Bullet]  # bullets / kpi_tiles / text use this
    chart: ChartSpec | None
    table: TableSpec | None
    cards: list[Card]


class Callout(Strict):
    kind: Literal["assumption", "data_gap", "risk", "vendor_reported", "client_ask"]
    text: str


class SlideSpec(Strict):
    id: str  # SL-01
    order: int
    archetype: Archetype
    section: str
    action_title: str
    left: Column
    right: Column
    callouts: list[Callout]
    footnote: str  # short source line shown on the slide
    evidence_ids: list[str]
    claim_ids: list[str]
    requirement_ids: list[str]
    speaker_notes: str


class DeckSpec(Strict):
    title: str
    subtitle: str
    client_name: str
    slides: list[SlideSpec]
