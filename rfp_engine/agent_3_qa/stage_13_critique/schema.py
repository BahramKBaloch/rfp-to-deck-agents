"""Stage 13 schemas: the Partner and CEO critiques (rubric scores and objections)."""

from __future__ import annotations

from typing import Literal

from rfp_engine.core.schemas.common import ObjectionCategory, Severity, Strict

# ---- Output (handed to other stages) ----
# Critique is both the LLM reply and the persisted 13_critique_<persona>_round_N artifact; ObjectionDraft and
# RubricScore are its parts.


class ObjectionDraft(Strict):
    target_id: str  # SL-03, LV-02, EV-007, CL-010 ...
    category: ObjectionCategory
    severity: Severity
    finding: str
    check_used: str  # what the critic looked at to conclude this
    required_fix: str


class RubricScore(Strict):
    criterion: Literal[
        "evidence_strength",
        "logic_and_structure",
        "realism_and_honesty",
        "constraint_fit",
        "executive_clarity",
        "actionability",
    ]
    rationale: str  # written before the score
    score: int  # 1-5, anchored descriptors in the prompt


class Critique(Strict):
    """LLM output of one critic persona."""

    persona_summary: str  # one paragraph verdict in persona voice
    rubric: list[RubricScore]
    objections: list[ObjectionDraft]
    would_sign: bool  # CEO: "would I sign this off?" / Partner: "would I send this to the client?"
