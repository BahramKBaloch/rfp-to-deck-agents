"""Stage 16 schemas: the traceability matrix (requirement -> claim -> evidence -> slide)."""

from __future__ import annotations

from typing import Literal

from rfp_engine.core.schemas.common import Strict

# ---- Output (handed to other stages) ----


class TraceRow(Strict):
    requirement_id: str
    requirement_text: str
    claim_ids: list[str]
    evidence_ids: list[str]
    lever_ids: list[str]
    initiative_ids: list[str]
    slide_ids: list[str]
    coverage: Literal["covered", "partial", "gap", "declared_out_of_scope"]


class TraceabilityMatrix(Strict):
    rows: list[TraceRow]
    orphan_claims: list[str]  # claims on slides that trace to no requirement
    unbound_numbers: list[str]  # numbers on slides with no NumberRef
    uncovered_requirements: list[str]
