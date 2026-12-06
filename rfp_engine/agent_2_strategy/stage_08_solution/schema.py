"""Stage 08 schemas: the solution plan (initiatives per scope area, risks, roadmap notes)."""

from __future__ import annotations

from typing import Literal

from rfp_engine.core.schemas.common import Strict

# ---- Output (handed to other stages) ----
# SolutionPlan is both the LLM reply and the persisted artifact.


class Initiative(Strict):
    id: str  # IN-01
    name: str
    scope_area_id: str
    requirement_ids: list[str]
    lever_ids: list[str]
    description: str
    phase: Literal["quick_win", "foundation", "scale"]
    start_month: int
    end_month: int
    dependencies: list[str]
    no_harm_guardrail: str
    risks: list[str]


class SolutionArea(Strict):
    scope_area_id: str
    summary: str
    initiatives: list[Initiative]
    out_of_scope: list[str]  # explicitly not doing (and why) - guards scope creep


class Risk(Strict):
    id: str  # RK-01
    description: str
    likelihood: Literal["low", "medium", "high"]
    impact: Literal["low", "medium", "high"]
    mitigation: str
    owner: str


class SolutionPlan(Strict):
    areas: list[SolutionArea]
    risks: list[Risk]
    roadmap_notes: list[str]
