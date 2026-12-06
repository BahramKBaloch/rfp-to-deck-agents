"""Run tab 2 · Requirements: what stage 01 Intake extracted from the RFP, plus the stage 02 constraint review.

Shows the client profile, deliverable spec, KPI targets, constraints (with their check status), scope areas,
requirements, open questions and the quote-verification report.
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from rfp_engine.core.format import money
from rfp_engine.core.format import value as fmt_value
from rfp_engine.ui import data
from rfp_engine.ui.data import RunData
from rfp_engine.ui.helpers import VERDICT_TINTS, bullets, md, not_yet, render_mapping, table


def render(run: RunData) -> None:
    """Client profile, deliverable spec, KPIs, constraints with check status, scope, requirements, open questions."""
    ex = run.extraction
    if ex is None:
        not_yet("Requirements", "01_intake")
        return
    left, right = st.columns(2, gap="large")
    with left:
        st.subheader("Client")
        st.markdown(md(f"**{ex.client.name}** · {ex.client.industry} · reporting currency `{ex.client.currency or 'n/a'}`"))
        st.markdown(md(ex.client.problem_statement))
        bullets(ex.client.size_facts, "")
    with right:
        st.subheader("Deliverable")
        d = ex.deliverable
        bounds = f"{d.slide_min or '?'}-{d.slide_max or '?'} slides" if (d.slide_min or d.slide_max) else "slide count not specified"
        st.markdown(md(f"**{d.format or 'not specified'}** · {bounds} · aspect {d.aspect or 'n/a'}"))
        for label, items in (("Layout rules", d.layout_rules), ("Required sections", d.required_sections), ("Other", d.other)):
            if items:
                st.markdown(f"*{label}:* " + md("; ".join(items)))
    st.subheader("KPI targets")
    table(_kpi_frame(run), hide_index=True, width="stretch")
    _constraints_section(run)
    st.subheader("Scope areas")
    table(pd.DataFrame([{"id": s.id, "name": s.name, "items": ", ".join(s.items), "quote": s.source_quote} for s in ex.scope_areas]),
                 hide_index=True, width="stretch")
    st.subheader("Requirements")
    table(pd.DataFrame([r.model_dump() for r in ex.requirements]), hide_index=True, width="stretch",
                 column_config={"must_have": st.column_config.CheckboxColumn("must have")})
    cols = st.columns(2, gap="large")
    with cols[0]:
        st.subheader("Open questions")
        bullets(ex.open_questions, "None recorded.")
        if ex.evaluation_criteria:
            st.markdown("**Evaluation criteria:** " + md("; ".join(ex.evaluation_criteria)))
    with cols[1]:
        st.subheader("Quote verification")
        report = run.get("01_intake_report")
        if report is None:
            st.caption("Intake report not written.")
        else:
            render_mapping(report)


def _kpi_frame(run: RunData) -> pd.DataFrame:
    ex = run.extraction
    rows = []
    for k in ex.kpis if ex else []:
        cur = k.currency or ex.client.currency
        rows.append({"id": k.id, "KPI": k.name, "baseline": _kpi_value(k.baseline, k.unit, cur, False),
                     "target": _kpi_value(k.target, k.unit, cur, k.target_is_relative_pct), "direction": k.direction,
                     "horizon (months)": k.horizon_months, "quote": k.source_quote})
    return pd.DataFrame(rows)


def _kpi_value(v: float | None, unit: str, currency: str, relative_pct: bool) -> str:
    if v is None:
        return "data gap"
    if relative_pct:
        return f"{v:+g}% (relative)"
    return fmt_value(v, unit, currency)


def _constraints_section(run: RunData) -> None:
    ex = run.extraction
    st.subheader("Constraints")
    status = data.constraint_check_status(run)
    rows = []
    for c in ex.constraints:
        params = {"amount": money(c.amount, c.currency or ex.client.currency) if c.amount is not None else "",
                  "period": f"{c.period_months} mo" if c.period_months else "", "months": f"{c.months} mo" if c.months else "",
                  "solution": c.solution, "metric": c.metric, "rule": c.rule}
        rows.append({"id": c.id, "kind": c.kind, "constraint": c.text, "parameters": ", ".join(f"{k}: {v}" for k, v in params.items() if v),
                     "check": status.get(c.id, "not checked"), "ambiguous": c.is_ambiguous, "note": c.ambiguity_note, "quote": c.source_quote})
    df = pd.DataFrame(rows)
    if df.empty:
        st.caption("No constraints extracted.")
        return
    table(df.style.map(_check_tint, subset=["check"]), hide_index=True, width="stretch")
    review = run.get("02_constraint_review")
    if review is not None:
        cols = st.columns(3)
        with cols[0]:
            st.markdown("**Conflicts**")
            bullets([f"{', '.join(x.constraint_ids)}: {x.description}" for x in review.conflicts], "None found.")
        with cols[1]:
            st.markdown("**Ambiguities**")
            bullets(review.ambiguities, "None found.")
        with cols[2]:
            st.markdown("**Assumptions we will make**")
            bullets(review.assumptions_we_will_make, "None.")


def _check_tint(v: str) -> str:
    return {"pass": f"background-color: {VERDICT_TINTS['realistic']}", "fail": f"background-color: {VERDICT_TINTS['unrealistic']}"}.get(v, "")
