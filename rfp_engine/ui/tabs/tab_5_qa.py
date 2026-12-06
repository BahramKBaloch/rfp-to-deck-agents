"""Run tab 5 · QA: gate history (stage 14), deterministic checks (stage 12), critic rubric scores and verdicts (stage 13)
and the objection ledger.
"""

from __future__ import annotations

from collections import Counter

import pandas as pd
import streamlit as st

from rfp_engine.ui.data import RunData
from rfp_engine.ui.helpers import md, not_yet, table


def render(run: RunData) -> None:
    """Gate history, deterministic checks per round, rubric scores, objection ledger and critic verdicts."""
    rounds = run.qa_rounds
    if not rounds and not run.objections:
        not_yet("QA results", "12_checks")
        return
    st.subheader("Gate history")
    if run.gate_history:
        table(pd.DataFrame([{"round": g.round, "decision": g.decision, "checks passed": f"{sum(c.passed for c in g.checks)}/{len(g.checks)}",
                                    "rubric min": g.rubric_min, "open blockers": g.open_blockers, "open majors": g.open_majors,
                                    "routed to": ", ".join(g.route_to), "reason": g.reason} for g in run.gate_history]),
                     hide_index=True, width="stretch")
    else:
        st.caption("No gate decision yet.")
    if rounds:
        rnd = st.segmented_control("QA round", rounds, default=rounds[-1], format_func=lambda r: f"Round {r}", required=True,
                                   key=f"qa_round_{run.run_id}")
        cols = st.columns([3, 2], gap="large")
        with cols[0]:
            st.markdown("**Deterministic checks**")
            checks = run.checks(rnd)
            if checks:
                table(pd.DataFrame([{"check": c.check_id, "name": c.name, "passed": c.passed, "severity": c.severity,
                                            "targets": ", ".join(c.target_ids), "detail": c.detail} for c in checks]),
                             hide_index=True, width="stretch", column_config={"passed": st.column_config.CheckboxColumn("passed")})
            else:
                st.caption("Checks not written for this round.")
        with cols[1]:
            st.markdown("**Rubric scores (1-5)**")
            rubric = _rubric_frame(run)
            if rubric.empty:
                st.caption("No critiques yet.")
            else:
                table(rubric, width="stretch")
        _critics_said(run, rnd)
    _objection_ledger(run)


def _rubric_frame(run: RunData) -> pd.DataFrame:
    rows = []
    for rnd in run.qa_rounds:
        for persona in ("partner", "ceo"):
            crit = run.critique(persona, rnd)
            for s in crit.rubric if crit else []:
                rows.append({"criterion": s.criterion.replace("_", " "), "column": f"{persona.title() if persona == 'partner' else 'CEO'} R{rnd}",
                             "score": s.score})
    if not rows:
        return pd.DataFrame()
    order = list(dict.fromkeys(r["column"] for r in rows))
    return pd.DataFrame(rows).pivot_table(index="criterion", columns="column", values="score", aggfunc="first")[order]


def _critics_said(run: RunData, rnd: int) -> None:
    st.markdown("**What the critics said**")
    cols = st.columns(2, gap="large")
    for col, persona, title in ((cols[0], "partner", "Partner"), (cols[1], "ceo", "CEO")):
        crit = run.critique(persona, rnd)
        with col.container(border=True):
            if crit is None:
                st.caption(f"{title}: no critique for round {rnd}.")
                continue
            st.badge("would sign" if crit.would_sign else "would not sign", color="green" if crit.would_sign else "orange")
            st.markdown(f"**{title}:** {md(crit.persona_summary)}")
            for o in crit.objections:
                st.markdown(f"- `{o.severity}` {o.category} on `{o.target_id}`: {md(o.finding)} *Fix:* {md(o.required_fix)}")
            with st.expander("Rubric rationale"):
                for s in crit.rubric:
                    st.caption(f"{s.criterion.replace('_', ' ')} {s.score}/5: {md(s.rationale)}")


def _objection_ledger(run: RunData) -> None:
    st.subheader("Objection ledger")
    objs = run.objections
    if not objs:
        st.caption("No objections raised.")
        return
    counts = Counter(o.status for o in objs)
    st.caption(" · ".join(f"{k.replace('_', ' ')}: {v}" for k, v in counts.most_common()))
    status_f = st.multiselect("Status", sorted(counts), default=sorted(counts), key=f"obj_status_{run.run_id}")
    table(pd.DataFrame([{"id": o.id, "round": o.round, "raised by": o.raised_by, "severity": o.severity, "category": o.category,
                                "target": o.target_id, "status": o.status, "owner": o.owner, "finding": o.finding, "required fix": o.required_fix,
                                "response": o.response, "response evidence": ", ".join(o.response_evidence_ids)}
                               for o in objs if o.status in status_f]), hide_index=True, width="stretch")
