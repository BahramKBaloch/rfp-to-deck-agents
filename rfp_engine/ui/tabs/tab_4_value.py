"""Run tab 4 · Value: the stage 05 business case (headline numbers, waterfall, benefit curve, levers, costs)
and the stage 06 target-realism verdicts.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import altair as alt
import pandas as pd
import streamlit as st

from rfp_engine.core.format import money
from rfp_engine.ui.data import RunData
from rfp_engine.ui.helpers import SERIES_BLUE, TOTAL_GREY, VERDICT_TINTS, bullets, md, not_yet, table


def render(run: RunData) -> None:
    """Business case headline metrics, cost vs cap, waterfall, benefit curve, levers, costs and realism."""
    bc = run.business_case
    if bc is None:
        not_yet("The business case", "05_value_model")
    else:
        _value_headline(run)
        div, suffix = scale(bc.annual_run_rate_total.high, bc.cumulative_benefit_horizon.high, bc.costs_total)
        unit = md(f"{bc.currency} {suffix}".strip())
        cols = st.columns(2, gap="large")
        with cols[0]:
            st.markdown(f"**Annual run-rate by lever (base, {unit})**")
            st.altair_chart(_waterfall_chart(run, div, suffix), width="stretch")
        with cols[1]:
            st.markdown(f"**Cumulative benefit vs cost (base, {unit})**")
            st.line_chart(_cumulative_frame(run, div), color=[SERIES_BLUE, TOTAL_GREY])
        if bc.pool_utilisation:
            st.caption(md(" · ".join(bc.pool_utilisation)))
    _levers_section(run)
    _realism_section(run)


def _value_headline(run: RunData) -> None:
    bc = run.business_case
    cur = bc.currency

    def rng(r: Any, fmt: Callable[[float], str]) -> str:
        return md(f"low {fmt(r.low)} · high {fmt(r.high)}")

    c = st.columns(5)
    c[0].metric("Annual run-rate (base)", money(bc.annual_run_rate_total.base, cur), help=rng(bc.annual_run_rate_total, lambda v: money(v, cur)))
    c[1].metric(f"Cumulative by month {bc.horizon_months}", money(bc.cumulative_benefit_horizon.base, cur),
                help=rng(bc.cumulative_benefit_horizon, lambda v: money(v, cur)))
    c[2].metric("ROI over horizon", f"{bc.roi_horizon.base:.1f}x", help=rng(bc.roi_horizon, lambda v: f"{v:.1f}x"))
    c[3].metric("Payback (base)", f"month {bc.payback_month_base}" if bc.payback_month_base is not None else "not within horizon")
    c[4].metric(f"Benefit by month {bc.ttv_months}" if bc.ttv_months is not None else "Benefit by TTV", money(bc.benefit_by_ttv_month.base, cur),
                help="Benefit realised by the time-to-value deadline")
    if bc.one_off_working_capital.base:
        st.caption(md(f"One-off working capital release {money(bc.one_off_working_capital.base, cur)} (base) is cash, kept out of P&L ROI."))
    if bc.budget_cap:
        share = bc.costs_total / bc.budget_cap
        text = (f"Cost {money(bc.costs_total, cur)} of {money(bc.budget_cap, cur)} cap ({share:.0%}) · headroom "
                f"{money(bc.budget_headroom or 0.0, cur)}")
        st.progress(min(max(share, 0.0), 1.0), text=md(text))
        if share > 1:
            st.error(md(f"Cost exceeds the budget cap by {money(bc.costs_total - bc.budget_cap, cur)}."), icon=":material/warning:")
    else:
        st.caption(md(f"Total cost {money(bc.costs_total, cur)} · no budget cap stated in the RFP."))


def scale(*values: float) -> tuple[float, str]:
    """Divisor and suffix (B / M / k / none) that keep chart values readable for any order of magnitude."""
    top = max((abs(v) for v in values), default=0.0)
    for div, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if top >= div:
            return div, suffix
    return 1.0, ""


def _waterfall_chart(run: RunData, div: float, suffix: str) -> alt.Chart:
    bc = run.business_case
    names = {lv.id: lv.name for lv in run.value_model.levers} if run.value_model else {}
    rows, cum = [], 0.0
    for w in bc.waterfall:
        v = w.annual_run_rate.base / div
        rows.append({"step": w.lever_id, "name": names.get(w.lever_id, w.lever_id), "start": cum, "end": cum + v, "value": v, "kind": "lever",
                     "range": f"{w.annual_run_rate.low / div:.2f} to {w.annual_run_rate.high / div:.2f}"})
        cum += v
    rows.append({"step": "Total", "name": "Total annual run-rate", "start": 0.0, "end": cum, "value": cum, "kind": "total",
                 "range": f"{bc.annual_run_rate_total.low / div:.2f} to {bc.annual_run_rate_total.high / div:.2f}"})
    df = pd.DataFrame(rows)
    order = list(df["step"])
    return (
        alt.Chart(df)
        .mark_bar(cornerRadius=3)
        .encode(
            x=alt.X("step:N", sort=order, title=None, axis=alt.Axis(labelAngle=0)),
            y=alt.Y("start:Q", title=f"{bc.currency} {suffix}".strip()),
            y2="end:Q",
            color=alt.Color("kind:N", scale=alt.Scale(domain=["lever", "total"], range=[SERIES_BLUE, TOTAL_GREY]), legend=None),
            tooltip=[alt.Tooltip("name:N", title="lever"), alt.Tooltip("value:Q", format=".2f", title=f"base ({suffix or 'units'})"),
                     alt.Tooltip("range:N", title=f"low to high ({suffix or 'units'})")],
        )
        .properties(height=340)
    )


def _cumulative_frame(run: RunData, div: float) -> pd.DataFrame:
    bc = run.business_case
    months = range(1, len(bc.benefits_by_month_base) + 1)
    benefit = pd.Series(bc.benefits_by_month_base, index=months, dtype=float).cumsum() / div
    monthly_cost = [bc.costs_by_year[min((m - 1) // 12, len(bc.costs_by_year) - 1)] / 12 if bc.costs_by_year else 0.0 for m in months]
    cost = pd.Series(monthly_cost, index=months, dtype=float).cumsum() / div
    return pd.DataFrame({"Cumulative benefit": benefit, "Cumulative cost": cost}).rename_axis("month")


def _levers_section(run: RunData) -> None:
    vm = run.value_model
    if vm is None:
        return
    bc = run.business_case
    rr = {w.lever_id: w.annual_run_rate for w in bc.waterfall} if bc else {}
    cur = run.currency
    st.subheader("Value levers")
    table(pd.DataFrame([{
        "id": lv.id, "lever": lv.name, "scope": lv.scope_area_id, "pool": lv.pool_id, "P&L effect": lv.pnl_effect,
        "impact % of pool": f"{lv.impact_pct_of_pool.low:g} / {lv.impact_pct_of_pool.base:g} / {lv.impact_pct_of_pool.high:g}",
        "run-rate (base)": money(rr[lv.id].base, cur) if lv.id in rr else "-", "start month": lv.start_month, "ramp months": lv.months_to_full,
        "evidence": ", ".join(lv.evidence_ids), "assumption": lv.is_assumption, "guardrail": lv.guardrail_metric} for lv in vm.levers]),
        hide_index=True, width="stretch")
    cols = st.columns(2, gap="large")
    with cols[0]:
        st.markdown("**Value pools**")
        table(pd.DataFrame([{"id": p.id, "pool": p.name, "baseline / yr": money(p.baseline_annual, cur), "kind": p.kind,
                                    "source": p.source, "note": p.note} for p in vm.pools]), hide_index=True, width="stretch")
    with cols[1]:
        st.markdown("**Cost build**")
        table(pd.DataFrame([{"id": c.id, "item": c.item, "category": c.category, "y1": money(c.y1, cur), "y2": money(c.y2, cur),
                                    "y3": money(c.y3, cur), "assumption": c.is_assumption} for c in vm.costs]), hide_index=True, width="stretch")
    if vm.assumptions:
        with st.expander("Modelling assumptions"):
            bullets(vm.assumptions, "")


def _realism_section(run: RunData) -> None:
    rd = run.realism
    st.subheader("Target realism")
    if rd is None:
        not_yet("Realism verdicts", "06_realism")
        return
    names = {k.id: k.name for k in run.extraction.kpis} if run.extraction else {}
    df = pd.DataFrame([{"KPI": f"{t.kpi_id} {names.get(t.kpi_id, '')}".strip(), "verdict": t.verdict, "required change": t.required_change,
                        "achievable (evidence)": t.achievable_range, "recommended target": t.recommended_target, "rationale": t.rationale,
                        "evidence": ", ".join(t.evidence_ids), "data gaps": "; ".join(t.data_gaps)} for t in rd.items])
    if df.empty:
        st.caption("No KPI verdicts.")
    else:
        table(df.style.map(lambda v: f"background-color: {VERDICT_TINTS[v]}" if v in VERDICT_TINTS else "", subset=["verdict"]),
                     hide_index=True, width="stretch")
    if rd.consistency_findings:
        st.markdown("**Consistency findings across the client's numbers**")
        bullets(rd.consistency_findings, "")
