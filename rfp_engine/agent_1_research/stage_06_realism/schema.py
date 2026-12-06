"""Stage 06 schemas: target realism verdicts per KPI and the claims the deck may make."""

from __future__ import annotations

from typing import Literal

from rfp_engine.core.schemas.common import Confidence, Strict

# ---- Output (handed to other stages) ----
# RealismDrafts is both the LLM reply and the persisted 06_realism artifact; TargetRealism is one of its items.
# Claim is derived by code (claims.py) and persisted as 06_claims.


class RealismDrafts(Strict):
    items: list[TargetRealism]
    consistency_findings: list[str]  # internal inconsistencies across the client's numbers


class TargetRealism(Strict):
    kpi_id: str
    required_change: str  # e.g. "-50% in 36 months"
    achievable_range: str  # evidence-backed, e.g. "-25% to -40%"
    verdict: Literal["realistic", "stretch", "unrealistic", "undeterminable"]
    rationale: str
    evidence_ids: list[str]
    data_gaps: list[str]
    recommended_target: str


class Claim(Strict):
    id: str  # CL-001
    text: str
    kind: Literal["fact", "benchmark", "estimate", "recommendation", "assumption"]
    evidence_ids: list[str]
    is_assumption: bool
    confidence: Confidence
