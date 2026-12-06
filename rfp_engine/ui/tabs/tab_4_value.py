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
from rfp_engine.ui import glossary
from rfp_engine.ui.data import RunData
from rfp_engine.ui.helpers import SERIES_BLUE, TOTAL_GREY, VERDICT_TINTS, bullets, md, not_yet, table


def render(run: RunData) -> None:
    """Business case headline metrics, cost vs cap, waterfall, benefit curve, levers, costs and realism."""
    _legend()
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
            st.caption("Blue = one lever (hover for its name and low-high range) · grey = total. "
                       "Working-capital and non-financial levers are not in the run-rate, so they are not shown.")
        with cols[1]:
            st.markdown(f"**Cumulative benefit vs cost (base, {unit})**")
            st.line_chart(_cumulative_frame(run, div), color=[SERIES_BLUE, TOTAL_GREY])
            st.caption("Payback is where the two lines cross. Each year's cost is spread evenly over its 12 months.")
        if bc.pool_utilisation:
            st.caption(md("**Share of each pool captured** (levers in one pool share what is left, so nothing is counted twice): "
                          + " · ".join(bc.pool_utilisation)))
    _levers_section(run)
    _realism_section(run)


def _value_headline(run: RunData) -> None:
    bc = run.business_case
    cur = bc.currency

    def tip(key: str | None, note: str = "", r: Any = None, fmt: Callable[[float], str] = lambda v: money(v, cur)) -> str:
        """Metric tooltip: what the figure is (glossary), a tab note, then what low / base / high are."""
        lines = [glossary.meaning("value_metric", key) if key else "", note]
        if r is not None:
            lines.append(f"Base = central case. Low (conservative) {fmt(r.low)} · high (optimistic) {fmt(r.high)}.")
        return md("  \n".join(x for x in lines if x))

    roi = bc.roi_horizon
    c = st.columns(5)
    c[0].metric("Annual run-rate (base)", money(bc.annual_run_rate_total.base, cur),
                help=tip("run_rate", "Not what year 1 earns: levers ramp up first.", bc.annual_run_rate_total))
    c[1].metric(f"Cumulative by month {bc.horizon_months}", money(bc.cumulative_benefit_horizon.base, cur),
                help=tip("cumulative", f"Horizon = {bc.horizon_months} months, after each lever's ramp-up.", bc.cumulative_benefit_horizon))
    # ROI gets its own wording: the glossary line uses a generic example, this one uses the run's own figure
    c[2].metric("ROI over horizon (net)", f"{roi.base:.1f}x",
                help=tip(None, f"Net return: (benefit over {bc.horizon_months} months − total programme cost, years 1-3) "
                             "÷ total cost. P&L only. "
                             f"{roi.base:.1f}x here means benefit ≈ {roi.base + 1:.1f}× cost.", roi, lambda v: f"{v:.1f}x"))
    c[3].metric("Payback (base)", f"month {bc.payback_month_base}" if bc.payback_month_base is not None else "not within horizon",
                help=tip("payback", "Base case only. It is where the two lines cross in the chart below."))
    ttv_note = (f"Deadline: month {bc.ttv_months}." if bc.ttv_months is not None
                else "The RFP sets no time-to-value deadline, so this is 0.")
    c[4].metric(f"Benefit by month {bc.ttv_months}" if bc.ttv_months is not None else "Benefit by time-to-value",
                money(bc.benefit_by_ttv_month.base, cur), help=tip("ttv_benefit", ttv_note, bc.benefit_by_ttv_month))
    if bc.one_off_working_capital.base:
        st.caption(md(f"One-off working capital release {money(bc.one_off_working_capital.base, cur)} (base) is cash, kept out of P&L ROI."))
    if bc.budget_cap:
        share = bc.costs_total / bc.budget_cap
        text = (f"Cost {money(bc.costs_total, cur)} of {money(bc.budget_cap, cur)} cap ({share:.0%}) · headroom "
                f"{money(bc.budget_headroom or 0.0, cur)}")
        st.progress(min(max(share, 0.0), 1.0), text=md(text))
        if bc.budget_headroom is not None and abs(bc.budget_cap - bc.costs_total - bc.budget_headroom) > 0.5:
            st.caption("The % uses all costs; headroom counts only costs inside the cap's period.")
        # same comparison as the engine's headroom (costs inside the cap's period); D5 on the QA tab is the verdict
        over = -bc.budget_headroom if bc.budget_headroom is not None else bc.costs_total - bc.budget_cap
        if over > 0.5:
            st.error(md(f"Costs inside the cap's period exceed the budget cap by {money(over, cur)}. "
                        "Check D5 on the QA tab for the verdict."), icon=":material/warning:")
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
    # same as the engine's monthly_costs: each year's cost spread evenly, nothing after the last costed year
    monthly_cost = [bc.costs_by_year[(m - 1) // 12] / 12 if (m - 1) // 12 < len(bc.costs_by_year) else 0.0 for m in months]
    cost = pd.Series(monthly_cost, index=months, dtype=float).cumsum() / div
    return pd.DataFrame({"Cumulative benefit": benefit, "Cumulative cost": cost}).rename_axis("month")


def _config(helps: dict[str, str], ticks: tuple[str, ...] = ()) -> dict[str, Any]:
    """``column_config`` giving every column a hover tooltip; ``ticks`` columns show True/False as a checkbox."""
    return {col: (st.column_config.CheckboxColumn(col, help=h) if col in ticks else st.column_config.Column(col, help=h))
            for col, h in helps.items()}


_ASSUMPTION_HELP = "Ticked = a modelled estimate, not evidence-backed, even when evidence ids are listed."

_LEVER_HELP = {
    "id": "LV- value lever id. The deck, QA and Traceability tabs use the same id.",
    "lever": "One way to create value. Proposed by the LLM, sized by code.",
    "scope area": "S- scope area: the RFP workstream this lever belongs to.",
    "pool": "P- value pool this lever acts on (see Value pools below). Empty for non-financial levers.",
    "P&L effect": "How the money is counted: revenue (margin only), cost reduction, cost avoidance, "
                  "working capital (one-off) or non-financial.",
    "impact % of pool (low / base / high)": "Share of the pool this lever captures in each scenario. "
                                            "Applied to what earlier levers in the same pool left, so nothing is counted twice.",
    "annual run-rate (base)": "Yearly P&L benefit once fully ramped, base case. "
                              "'-' = working-capital or non-financial lever (not in the run-rate).",
    "start month": "First programme month with benefit (month 1 = programme start).",
    "months to full": "Length of the straight-line ramp up to the full run-rate.",
    "evidence": "EV- evidence items that back or inform the size (Evidence tab). EV-K- = client's own baseline (T0).",
    "assumption": _ASSUMPTION_HELP,
    "guardrail metric": "Metric that must not get worse while this lever is pulled.",
}

_POOL_HELP = {
    "id": "P- value pool id (older runs: POOL-).",
    "pool": "Baseline money that levers act on.",
    "baseline": "Money the pool holds: per year, or a balance (e.g. average inventory) for working capital.",
    "kind": "What kind of money it holds. Same values as P&L effect, minus non-financial.",
    "source": "Where the baseline comes from: K- client KPI, EV- evidence item, or ASSUMPTION: text.",
    "note": "Model's note on the pool.",
}

_COST_HELP = {
    "id": "COST- programme cost line id.",
    "item": "What the money is spent on.",
    "category": "Type of cost: software, integration, people, change, data, contingency or other.",
    "year 1": "Cost in months 1-12, spread evenly per month.",
    "year 2": "Cost in months 13-24.",
    "year 3": "Cost in months 25-36. Nothing is costed after year 3.",
    "assumption": "Ticked = the model's estimate, not taken from evidence or the RFP.",
}

_REALISM_HELP = {
    "KPI": "K- client KPI target from the RFP, with its name.",
    "verdict": "realistic ≤ base of achievable · stretch = between base and high · unrealistic = beyond high · "
               "undeterminable = data missing. The cell colour repeats the word.",
    "required change": "What the target demands vs the baseline, computed by code. "
                       "'pts' = percentage points; '% relative' = change ÷ baseline.",
    "achievable (evidence)": "Change the evidence and the modelled levers support in the horizon. Vendor figures count as optimistic.",
    "recommended target": "What the proposal suggests committing to: keep it, split committed + stretch, re-base, or define first.",
    "rationale": "Why the verdict was given.",
    "evidence": "EV- evidence items behind the verdict. EV-K- = client's own baseline (T0).",
    "data gaps": "Data that would change the verdict if the client supplied it.",
}


def _levers_section(run: RunData) -> None:
    vm = run.value_model
    if vm is None:
        return
    bc = run.business_case
    rr = {w.lever_id: w.annual_run_rate for w in bc.waterfall} if bc else {}
    scopes = {s.id: s.name for s in run.extraction.scope_areas} if run.extraction else {}
    cur = run.currency
    st.subheader("Value levers")
    table(pd.DataFrame([{
        "id": lv.id, "lever": lv.name,
        "scope area": f"{lv.scope_area_id} · {scopes[lv.scope_area_id]}" if lv.scope_area_id in scopes else lv.scope_area_id,
        "pool": lv.pool_id, "P&L effect": glossary.name("pnl_effect", lv.pnl_effect),
        "impact % of pool (low / base / high)":
            f"{lv.impact_pct_of_pool.low:g} / {lv.impact_pct_of_pool.base:g} / {lv.impact_pct_of_pool.high:g}",
        "annual run-rate (base)": money(rr[lv.id].base, cur) if lv.id in rr else "-", "start month": lv.start_month,
        "months to full": lv.months_to_full, "evidence": ", ".join(lv.evidence_ids), "assumption": lv.is_assumption,
        "guardrail metric": lv.guardrail_metric} for lv in vm.levers], columns=list(_LEVER_HELP)),
        hide_index=True, width="stretch", column_config=_config(_LEVER_HELP, ticks=("assumption",)))
    cols = st.columns(2, gap="large")
    with cols[0]:
        st.markdown("**Value pools**")
        table(pd.DataFrame([{"id": p.id, "pool": p.name,
                             "baseline": money(p.baseline_annual, cur) + (" (balance)" if p.kind == "working_capital_one_off" else " / yr"),
                             "kind": glossary.name("pool_kind", p.kind), "source": p.source, "note": p.note} for p in vm.pools],
                           columns=list(_POOL_HELP)),
              hide_index=True, width="stretch", column_config=_config(_POOL_HELP))
    with cols[1]:
        st.markdown("**Cost build**")
        table(pd.DataFrame([{"id": c.id, "item": c.item, "category": glossary.name("cost_category", c.category),
                             "year 1": money(c.y1, cur), "year 2": money(c.y2, cur), "year 3": money(c.y3, cur),
                             "assumption": c.is_assumption} for c in vm.costs], columns=list(_COST_HELP)),
              hide_index=True, width="stretch", column_config=_config(_COST_HELP, ticks=("assumption",)))
    if vm.assumptions:
        with st.expander("Modelling assumptions"):
            st.caption("Ids: C- constraint · K- KPI · P- pool · LV- lever · RC- root cause · CL- claim · EV- evidence.")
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
              hide_index=True, width="stretch", column_config=_config(_REALISM_HELP))
    if rd.consistency_findings:
        st.markdown("**Consistency findings across the client's numbers**")
        st.caption("Places where the client's own RFP numbers contradict each other, with the arithmetic.")
        bullets(rd.consistency_findings, "")


_TINT_NAMES = {"realistic": "green", "stretch": "amber", "unrealistic": "red", "undeterminable": "grey"}


def _legend() -> None:
    """The tab's "How to read this tab" box: scenarios, figures, enums and verdicts from the glossary, plus tab terms."""
    tints = " · ".join(f"{_TINT_NAMES.get(v, '?')} = {v}" for v in VERDICT_TINTS)
    glossary.legend(
        "scenario", "value_metric", "pnl_effect", "cost_category", "realism",
        intro="Stage 05 sizes value pools, levers and costs into a business case. "
              "Stage 06 judges whether each client KPI target can be reached.",
        extra=[
            ("impact % of pool  x / y / z", "Low / base / high share of a pool a lever captures. No double counting."),
            ("run-rate '-'", "Working-capital and non-financial levers: no run-rate, so not in the waterfall either."),
            ("pool kind", "Same values as P&L effect, minus non-financial."),
            ("assumption (ticked)", glossary.meaning("term", "assumption")),
            ("verdict colours", f"{tints}. The word in the cell carries the meaning."),
            ("M / k / B", "Millions / thousands / billions."),
            glossary.id_row("LV-"), glossary.id_row("P-", "P- / POOL-", "POOL- is the older id style."), glossary.id_row("S-"), glossary.id_row("K-"),
            glossary.id_row("EV-"), glossary.id_row("EV-K-"), glossary.id_row("COST-"), glossary.id_row("C-"),
        ])
