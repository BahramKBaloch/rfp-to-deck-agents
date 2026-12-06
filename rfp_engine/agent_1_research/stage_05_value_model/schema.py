"""Stage 05 schemas: value pools, levers and costs proposed by the LLM, and the business case computed in code."""

from __future__ import annotations

from typing import Literal

from rfp_engine.core.schemas.common import Range3, Strict

# ---- Output (handed to other stages) ----
# ValueModelDraft (with its levers, pools and costs) is both the LLM reply and the persisted artifact; BusinessCase is computed in code.


class ValueLever(Strict):
    """A source of value. Proposed by the LLM, sized and de-duplicated by code."""

    id: str  # LV-01
    name: str
    scope_area_id: str
    requirement_ids: list[str]
    root_cause_ids: list[str]
    kpi_ids: list[str]
    mechanism: str
    pool_id: str  # overlap group: levers in the same pool act on the *remaining* pool (no double count)
    pnl_effect: Literal["revenue_margin", "cost_reduction", "working_capital_one_off", "cost_avoidance", "non_financial"]
    impact_pct_of_pool: Range3  # share of the (remaining) pool captured, 0-100
    evidence_ids: list[str]
    is_assumption: bool
    start_month: int  # first month benefits appear
    months_to_full: int  # ramp length
    guardrail_metric: str  # what must not degrade while pulling this lever
    rationale: str


class ValuePool(Strict):
    """A baseline amount of money that levers can act on, e.g. 'annual wastage $15M'."""

    id: str  # POOL-WASTE
    name: str
    baseline_annual: float  # in client currency
    source: str  # K-### / EV-### / ASSUMPTION:...
    kind: Literal["revenue_margin", "cost_reduction", "working_capital_one_off", "cost_avoidance"]
    margin_rate: float | None  # for revenue pools: share of recovered revenue that becomes profit (0-1)
    note: str


class CostLine(Strict):
    id: str  # COST-01
    item: str
    category: Literal["software", "integration", "people", "change", "data", "contingency", "other"]
    y1: float
    y2: float
    y3: float
    basis: str  # how it was estimated
    is_assumption: bool
    evidence_ids: list[str]


class ValueModelDraft(Strict):
    """What the LLM proposes; the value engine computes everything else."""

    pools: list[ValuePool]
    levers: list[ValueLever]
    costs: list[CostLine]
    assumptions: list[str]


class WaterfallStep(Strict):
    lever_id: str
    pool_id: str
    pool_remaining_before: float
    annual_run_rate: Range3  # at full ramp
    cumulative_by_horizon: Range3


class BusinessCase(Strict):
    """Computed entirely in code (value engine). Never written by an LLM."""

    currency: str
    horizon_months: int
    waterfall: list[WaterfallStep]
    annual_run_rate_total: Range3
    benefits_by_month_base: list[float]
    cumulative_benefit_horizon: Range3
    benefit_by_ttv_month: Range3  # benefit realised by the time-to-value deadline
    ttv_months: int | None
    one_off_working_capital: Range3  # cash, excluded from P&L ROI
    costs_total: float
    costs_by_year: list[float]
    budget_cap: float | None
    budget_headroom: float | None
    roi_horizon: Range3  # (cumulative benefit - cost) / cost
    payback_month_base: int | None
    pool_utilisation: list[str]  # "POOL-X: 62% of baseline captured"
