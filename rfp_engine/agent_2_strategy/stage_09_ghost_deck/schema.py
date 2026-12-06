"""Stage 09 schemas: the ghost deck (one action title per slide) and the slide archetypes."""

from __future__ import annotations

from typing import Literal

from rfp_engine.core.schemas.common import Strict

Archetype = Literal[
    "title",  # cover: left = title block, right = context / ask
    "exec_summary",  # left = SCQA narrative, right = KPI target table with RAG
    "chart_insight",  # left = native chart, right = so-what bullets
    "table_insight",  # left = table, right = commentary
    "cards",  # left = 2-4 cards (initiatives / levers), right = mapping / value
    "two_text",  # left/right bullet columns (e.g. root causes vs evidence)
    "roadmap",  # left = phased table/timeline, right = milestones & gates
    "risks",  # left = risk table, right = mitigations / decision ask
]


# ---- Output (handed to other stages) ----
# GhostDeck is both the LLM reply and the persisted artifact.


class GhostSlide(Strict):
    order: int
    archetype: Archetype
    section: str
    action_title: str  # full-sentence so-what, readable as a storyline on its own
    purpose: str
    requirement_ids: list[str]
    key_line_index: int  # which storyline key line it supports (-1 for none)


class GhostDeck(Strict):
    slides: list[GhostSlide]
