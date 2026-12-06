"""Value engine: turns an LLM-proposed ``ValueModelDraft`` into a code-computed ``BusinessCase``.

Rules (pure Python, deterministic, unit-tested):

* **Pools, not levers, bound the money.** Levers are grouped by ``pool_id`` and applied in order of
  ``(start_month, id)``. Each lever captures ``impact_pct_of_pool`` percent of what is *left* of the pool
  after the earlier levers, so a pool can never be captured more than 100% (no double counting).
  The low / base / high scenarios are run independently.
* **Pool kind decides the accounting.** ``revenue_margin`` pools convert recovered revenue into profit via
  ``margin_rate`` (default 25%, recorded as an assumption); ``working_capital_one_off`` pools are one-off
  cash and are kept out of the monthly benefits, the waterfall and ROI; ``non_financial`` levers add 0.
* **Ramp.** A lever's monthly benefit is ``annual / 12 * ramp(m)``; the ramp is linear from ``start_month``
  and reaches 100% in month ``start_month + months_to_full - 1``.
* **Costs.** ``CostLine.y1..y3`` are spread evenly over months 1-12, 13-24 and 25-36.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from rfp_engine.agent_1_research.stage_01_intake.schema import Constraint, RFPExtraction
from rfp_engine.core.schemas.common import Range3

from .schema import BusinessCase, CostLine, ValueLever, ValueModelDraft, ValuePool, WaterfallStep

DEFAULT_HORIZON_MONTHS = 36
DEFAULT_MARGIN_RATE = 0.25
COST_YEARS = 3
SCENARIOS = ("low", "base", "high")

WORKING_CAPITAL = "working_capital_one_off"


# --------------------------------------------------------------------------- small helpers


def ramp_factor(month: int, start_month: int, months_to_full: int) -> float:
    """Share of the full run rate realised in ``month`` (1-indexed) for a linear ramp."""
    start = max(1, start_month)
    if month < start:
        return 0.0
    length = max(1, months_to_full)
    return min(1.0, (month - start + 1) / length)


def cumulative_ramp(months: int, start_month: int, months_to_full: int) -> float:
    """Sum of ``ramp_factor`` over months 1..months (i.e. full-rate months realised)."""
    return sum(ramp_factor(m, start_month, months_to_full) for m in range(1, months + 1))


def monthly_costs(costs: Iterable[CostLine], months: int) -> list[float]:
    """Cost per month for months 1..months; each year's cost is spread evenly, nothing after year 3."""
    by_year = costs_by_year(costs)
    out: list[float] = []
    for m in range(1, months + 1):
        year = (m - 1) // 12
        out.append(by_year[year] / 12 if year < COST_YEARS else 0.0)
    return out


def costs_by_year(costs: Iterable[CostLine]) -> list[float]:
    """Total cost per programme year ``[y1, y2, y3]``."""
    lines = list(costs)
    return [sum(c.y1 for c in lines), sum(c.y2 for c in lines), sum(c.y3 for c in lines)]


def costs_within_months(costs: Iterable[CostLine], months: int) -> float:
    """Cost incurred in months 1..months (pro-rata within a year)."""
    return sum(monthly_costs(costs, min(months, 12 * COST_YEARS)))


def resolve_horizon(extraction: RFPExtraction, horizon_months: int | None = None) -> int:
    """Explicit horizon, else the longest KPI horizon in the RFP, else 36 months."""
    if horizon_months is not None:
        if horizon_months < 1:
            raise ValueError(f"horizon_months must be >= 1, got {horizon_months}")
        return horizon_months
    horizons = [k.horizon_months for k in extraction.kpis if k.horizon_months and k.horizon_months > 0]
    return max(horizons) if horizons else DEFAULT_HORIZON_MONTHS


_CAPEX = re.compile(r"\b(capex|capital (?:expenditure|spend))\b", re.IGNORECASE)
_OPEX = re.compile(r"\b(opex|operating (?:expenditure|spend))\b", re.IGNORECASE)


def cap_scope(cap: Constraint) -> str | None:
    """'capex' / 'opex' when a budget cap limits only that type of spend, else None (a total cap).

    "Capex may not exceed 3M" is a sub-cap; "9.5M (opex and capex combined)" is a total cap.
    """
    text = f"{cap.text} {cap.rule}"
    capex, opex = bool(_CAPEX.search(text)), bool(_OPEX.search(text))
    if capex != opex:
        return "capex" if capex else "opex"
    return None


def first_constraint(extraction: RFPExtraction, kind: str) -> Constraint | None:
    """First constraint of ``kind`` that carries its numeric parameter (amount for caps, months for TTV).

    For budget caps a total cap is preferred over a capex-/opex-only sub-cap.
    """
    if kind == "budget_cap":
        caps = [c for c in extraction.constraints if c.kind == kind and c.amount is not None]
        return next((c for c in caps if cap_scope(c) is None), caps[0] if caps else None)
    if kind == "time_to_value":
        return next((c for c in extraction.constraints if c.kind == kind and c.months is not None), None)
    return next((c for c in extraction.constraints if c.kind == kind), None)


def _range(values: dict[str, float]) -> Range3:
    return Range3(low=values["low"], base=values["base"], high=values["high"])


def _zero() -> dict[str, float]:
    return {s: 0.0 for s in SCENARIOS}


# --------------------------------------------------------------------------- validation


def _validate(draft: ValueModelDraft) -> dict[str, ValuePool]:
    """Fail loudly on drafts the engine cannot compute honestly; returns pools by id."""
    pools: dict[str, ValuePool] = {}
    for p in draft.pools:
        if p.id in pools:
            raise ValueError(f"Duplicate pool id {p.id!r} in value model")
        if p.baseline_annual < 0:
            raise ValueError(f"Pool {p.id} has a negative baseline_annual ({p.baseline_annual})")
        if p.margin_rate is not None and not 0 < p.margin_rate <= 1:
            raise ValueError(f"Pool {p.id} margin_rate must be in (0, 1], got {p.margin_rate}")
        pools[p.id] = p
    seen: set[str] = set()
    for lv in draft.levers:
        if lv.id in seen:
            raise ValueError(f"Duplicate lever id {lv.id!r} in value model")
        seen.add(lv.id)
        if lv.pnl_effect == "non_financial" and not lv.pool_id:
            continue
        if lv.pool_id not in pools:
            known = ", ".join(sorted(pools)) or "(none)"
            raise ValueError(f"Lever {lv.id} references unknown pool_id {lv.pool_id!r}; known pools: {known}")
        r = lv.impact_pct_of_pool
        if r.low < 0 or r.high > 100:
            raise ValueError(f"Lever {lv.id} impact_pct_of_pool must be within 0-100, got {r.low}/{r.base}/{r.high}")
    return pools


# --------------------------------------------------------------------------- pool waterfall


class _LeverResult:
    """Captured annual amounts of one lever (gross = share of pool, net = P&L / cash effect)."""

    def __init__(self, lever: ValueLever, pool: ValuePool, remaining_before: float, gross: dict[str, float], net: dict[str, float]):
        self.lever = lever
        self.pool = pool
        self.remaining_before = remaining_before
        self.gross = gross
        self.net = net


def _ordered_levers(levers: list[ValueLever]) -> list[ValueLever]:
    return sorted(levers, key=lambda lv: (lv.start_month, lv.id))


def _pool_results(pool: ValuePool, levers: list[ValueLever]) -> list[_LeverResult]:
    """Apply the pool's levers multiplicatively on the remaining pool, per scenario."""
    remaining = {s: pool.baseline_annual for s in SCENARIOS}
    margin = pool.margin_rate if pool.margin_rate is not None else DEFAULT_MARGIN_RATE
    out: list[_LeverResult] = []
    for lv in _ordered_levers(levers):
        before = remaining["base"]
        gross: dict[str, float] = {}
        for s in SCENARIOS:
            share = getattr(lv.impact_pct_of_pool, s) / 100.0
            gross[s] = remaining[s] * share
            remaining[s] -= gross[s]
        rate = margin if pool.kind == "revenue_margin" else 1.0
        net = {s: gross[s] * rate for s in SCENARIOS}
        out.append(_LeverResult(lv, pool, before, gross, net))
    return out


def _all_results(draft: ValueModelDraft, pools: dict[str, ValuePool]) -> list[_LeverResult]:
    """Lever results in pool order (as listed in the draft), then (start_month, id) within a pool."""
    results: list[_LeverResult] = []
    for pool in pools.values():
        members = [lv for lv in draft.levers if lv.pool_id == pool.id and lv.pnl_effect != "non_financial"]
        results.extend(_pool_results(pool, members))
    return results


def _utilisation_notes(pools: dict[str, ValuePool], results: list[_LeverResult]) -> list[str]:
    notes: list[str] = []
    for pool in pools.values():
        mine = [r for r in results if r.pool.id == pool.id]
        pct = {s: (sum(r.gross[s] for r in mine) / pool.baseline_annual * 100) if pool.baseline_annual else 0.0 for s in SCENARIOS}
        line = (f"{pool.id}: {pct['base']:.0f}% of baseline captured (base; low {pct['low']:.0f}%, high {pct['high']:.0f}%)"
                + ("" if mine else " - no levers"))
        if pool.kind == WORKING_CAPITAL:
            line += " - one-off working capital, excluded from P&L benefits and ROI"
        elif pool.kind == "revenue_margin" and mine:
            margin = pool.margin_rate if pool.margin_rate is not None else DEFAULT_MARGIN_RATE
            gross_b, net_b = sum(r.gross["base"] for r in mine), sum(r.net["base"] for r in mine)
            line += (f" - revenue pool: only {margin:.0%} margin on recovered revenue counts as profit "
                     f"({gross_b:,.0f} revenue -> {net_b:,.0f} profit per year, base)")
        notes.append(line)
        if pool.kind == "revenue_margin" and pool.margin_rate is None:
            notes.append(f"{pool.id}: ASSUMPTION - margin_rate not given; {DEFAULT_MARGIN_RATE:.0%} of recovered revenue counted as profit")
    return notes


# --------------------------------------------------------------------------- benefits over time


def _monthly_benefits(pnl: list[_LeverResult], months: int, scenario: str) -> list[float]:
    out = [0.0] * months
    for r in pnl:
        monthly = r.net[scenario] / 12
        for m in range(1, months + 1):
            out[m - 1] += monthly * ramp_factor(m, r.lever.start_month, r.lever.months_to_full)
    return out


def _cumulative(pnl: list[_LeverResult], months: int) -> dict[str, float]:
    return {s: sum(r.net[s] / 12 * cumulative_ramp(months, r.lever.start_month, r.lever.months_to_full) for r in pnl) for s in SCENARIOS}


def cumulative_benefit_at(draft: ValueModelDraft, month: int) -> Range3:
    """Cumulative P&L benefit (low/base/high) realised in months 1..month. Working capital excluded."""
    pools = _validate(draft)
    pnl = [r for r in _all_results(draft, pools) if r.pool.kind != WORKING_CAPITAL]
    return _range(_cumulative(pnl, max(0, month)))


def _payback_month(benefits: list[float], costs: list[float]) -> int | None:
    cum_b = cum_c = 0.0
    for m, (b, c) in enumerate(zip(benefits, costs, strict=True), start=1):
        cum_b += b
        cum_c += c
        if cum_b > 0 and cum_b >= cum_c:
            return m
    return None


# --------------------------------------------------------------------------- public API


def compute_business_case(draft: ValueModelDraft, extraction: RFPExtraction, *, horizon_months: int | None = None) -> BusinessCase:
    """Compute the full business case from a value-model draft.

    Raises ``ValueError`` for drafts that cannot be computed honestly (unknown pool, impact outside
    0-100%, duplicate ids, no costs) so the pipeline can route the problem back to the LLM.
    """
    pools = _validate(draft)
    horizon = resolve_horizon(extraction, horizon_months)
    results = _all_results(draft, pools)
    pnl = [r for r in results if r.pool.kind != WORKING_CAPITAL]
    wc = [r for r in results if r.pool.kind == WORKING_CAPITAL]

    waterfall = [
        WaterfallStep(
            lever_id=r.lever.id,
            pool_id=r.pool.id,
            pool_remaining_before=r.remaining_before,
            annual_run_rate=_range(r.net),
            cumulative_by_horizon=_range({s: r.net[s] / 12 * cumulative_ramp(horizon, r.lever.start_month, r.lever.months_to_full) for s in SCENARIOS}),
        )
        for r in pnl
    ]
    run_rate = {s: sum(r.net[s] for r in pnl) for s in SCENARIOS}
    one_off = {s: sum(r.net[s] for r in wc) for s in SCENARIOS}
    cumulative = _cumulative(pnl, horizon)

    ttv_c = first_constraint(extraction, "time_to_value")
    ttv = ttv_c.months if ttv_c is not None else None
    by_ttv = _cumulative(pnl, ttv) if ttv is not None else _zero()

    by_year = costs_by_year(draft.costs)
    costs_total = sum(by_year)
    if costs_total <= 0:
        raise ValueError("Value model has no costs (sum of CostLine y1..y3 is 0); ROI and payback cannot be computed")

    cap_c = first_constraint(extraction, "budget_cap")
    budget_cap = cap_c.amount if cap_c is not None else None
    headroom = None
    if cap_c is not None and budget_cap is not None:
        headroom = budget_cap - cap_compared_costs(draft.costs, cap_c)

    benefits_base = _monthly_benefits(pnl, horizon, "base")
    return BusinessCase(
        currency=extraction.client.currency,
        horizon_months=horizon,
        waterfall=waterfall,
        annual_run_rate_total=_range(run_rate),
        benefits_by_month_base=benefits_base,
        cumulative_benefit_horizon=_range(cumulative),
        benefit_by_ttv_month=_range(by_ttv),
        ttv_months=ttv,
        one_off_working_capital=_range(one_off),
        costs_total=costs_total,
        costs_by_year=by_year,
        budget_cap=budget_cap,
        budget_headroom=headroom,
        roi_horizon=_range({s: (cumulative[s] - costs_total) / costs_total for s in SCENARIOS}),
        payback_month_base=_payback_month(benefits_base, monthly_costs(draft.costs, horizon)),
        pool_utilisation=_utilisation_notes(pools, results),
    )


def cap_compared_costs(costs: Iterable[CostLine], cap: Constraint) -> float:
    """Costs that count against a budget cap: those inside ``period_months`` if set, else all costs."""
    lines = list(costs)
    if cap.period_months:
        return costs_within_months(lines, cap.period_months)
    return sum(costs_by_year(lines))
