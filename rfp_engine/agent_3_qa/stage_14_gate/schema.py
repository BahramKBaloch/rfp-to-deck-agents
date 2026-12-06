"""Stage 14 schemas: objections in the ledger, who must answer them, and the gate decision."""

from __future__ import annotations

from typing import Literal

from rfp_engine.agent_3_qa.stage_12_checks.schema import CheckResult
from rfp_engine.agent_3_qa.stage_13_critique.schema import RubricScore
from rfp_engine.core.schemas.common import ObjectionCategory, Severity, Strict

# Who must answer an objection. "value" means the numbers (value model and business case); it is not a fourth agent.
Owner = Literal["research", "value", "strategy"]

# Objection owner -> the agent that answers it (shown as the speaker on objection_resolved events).
OWNER_AGENT: dict[str, str] = {"research": "research", "value": "research", "strategy": "strategy"}

# Objection category -> owner that must respond (15_respond turns the owners into a rework route, see the glossary)
ROUTING: dict[str, Owner] = {
    "hallucination": "research",
    "evidence": "research",
    "double_count": "value",
    "constraint": "value",
    "overpromise": "strategy",
    "logic": "strategy",
    "scope": "strategy",
    "clarity": "strategy",
    "format": "strategy",
}


# ---- Output (handed to other stages) ----


class Objection(Strict):
    id: str  # OBJ-01-03 (round-index)
    round: int
    raised_by: Literal["partner", "ceo", "deterministic"]
    target_id: str
    category: ObjectionCategory
    severity: Severity
    finding: str
    check_used: str
    required_fix: str
    owner: Owner
    status: Literal["open", "fixed", "rebutted", "rebuttal_rejected", "waived", "carried_to_open_issues"]
    response: str
    response_evidence_ids: list[str]


class GateResult(Strict):
    round: int
    checks: list[CheckResult]
    partner_scores: list[RubricScore]
    ceo_scores: list[RubricScore]
    rubric_min: float
    open_blockers: int
    open_majors: int
    decision: Literal["pass", "revise", "force_exit"]
    route_to: list[Owner]
    reason: str
