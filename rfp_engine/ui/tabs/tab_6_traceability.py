"""Run tab 6 · Traceability: the stage 16 requirement -> claims -> evidence -> slides matrix, with a drill-down per requirement.

Coverage values, tiers and id prefixes are labelled from ``rfp_engine.ui.glossary`` (display only).
"""

from __future__ import annotations

from collections import Counter

import pandas as pd
import streamlit as st

from rfp_engine.core.format import value as fmt_value
from rfp_engine.ui import data, glossary
from rfp_engine.ui.data import RunData
from rfp_engine.ui.helpers import md, not_yet, table

# the three warnings under the matrix: (label, one-line meaning)
_WARNINGS = {
    "uncovered": ("Uncovered requirements", ("Must-have content requirements (not deliverable/evaluation) on no slide. Part of D8; "
                  "uncovered KPIs show on the QA tab under D8.")),
    "orphans": ("Orphan claims", "Claims on slides that trace back to no requirement."),
    "unbound": ("Unbound numbers", "Numbers on slides with no source. Same test as check D3."),
}

_MATRIX_HELP = {
    "requirement": "R- id: a requirement from the RFP (stage 01).",
    "text": "The requirement as written in the RFP.",
    "claims": "CL- claims on slides that cite this requirement.",
    "evidence": "EV- items behind those claims, levers and slides. EV-K- = the client's own baseline (T0).",
    "levers": "LV- value levers sized for this requirement.",
    "initiatives": "IN- solution pieces that match it or share one of its levers.",
    "slides": "SL- slide ids where it appears (an id, not the slide's position).",
}


def render(run: RunData) -> None:
    """Requirement -> claims -> evidence -> slides matrix with a drill-down per requirement."""
    glossary.legend(
        "coverage", "tier",
        intro="Each RFP requirement traced to the levers, claims, evidence and slides that answer it (stage 16). "
              "Same table as exports/traceability.csv.",
        extra=[*_WARNINGS.values(),
               ("(assumption)", glossary.meaning("term", "assumption")),
               ("→ EV-… / no evidence", "The evidence ids a claim cites."),
               ("Ids that resolve to nothing", "Ids in the matrix not found in claims, evidence or the deck (data error).")],
    )
    tm = run.traceability
    if tm is None:
        not_yet("The traceability matrix", "16_finalize")
        return
    cov = Counter(r.coverage for r in tm.rows)
    c = st.columns(4)
    for i, k in enumerate(("covered", "partial", "gap", "declared_out_of_scope")):
        c[i].metric(glossary.name("coverage", k), cov.get(k, 0), help=md(glossary.meaning("coverage", k)))
    cfg = {k: st.column_config.Column(k, help=md(v)) for k, v in _MATRIX_HELP.items()}
    cfg["coverage"] = st.column_config.Column("coverage", help=glossary.help_text("coverage"))
    table(pd.DataFrame([{"requirement": r.requirement_id, "text": r.requirement_text,
                         "coverage": glossary.name("coverage", r.coverage),
                         "claims": ", ".join(r.claim_ids), "evidence": ", ".join(r.evidence_ids), "levers": ", ".join(r.lever_ids),
                         "initiatives": ", ".join(r.initiative_ids), "slides": ", ".join(r.slide_ids)} for r in tm.rows]),
          hide_index=True, width="stretch", column_config=cfg)
    for key, items in (("uncovered", tm.uncovered_requirements), ("orphans", tm.orphan_claims),
                       ("unbound", tm.unbound_numbers)):
        if items:
            label, meaning = _WARNINGS[key]
            st.warning(f"**{label}** ({md(meaning)}): {md(', '.join(items))}")
    if not tm.rows:
        return
    st.subheader("Drill down")
    texts = {r.requirement_id: r.requirement_text for r in tm.rows}
    req = st.selectbox("Requirement", list(texts), format_func=lambda r: f"{r} · {texts[r][:90]}", key=f"trace_req_{run.run_id}")
    _trace_drilldown(run, req)


def _trace_drilldown(run: RunData, requirement_id: str) -> None:
    links = data.trace_links(run, requirement_id)
    cols = st.columns(3, gap="medium")
    with cols[0]:
        st.markdown("**Claims**")
        for cl in links.claims:
            flag = " *(assumption)*" if cl.is_assumption else ""
            st.markdown(f"- `{cl.id}` {md(cl.text)}{flag} → {', '.join(cl.evidence_ids) or 'no evidence'}")
        if not links.claims:
            st.caption("No linked claims.")
        elif any(cl.is_assumption for cl in links.claims):
            st.caption(md(f"*(assumption)*: {glossary.meaning('term', 'assumption')}"))
    with cols[1]:
        st.markdown("**Evidence**")
        for e in links.evidence:
            st.markdown(md(f"- `{e.id}` {glossary.label('tier', e.tier)} · {e.publisher}: {e.metric} = {fmt_value(e.value, e.unit, run.currency)}"))
        if not links.evidence:
            st.caption("No linked evidence.")
    with cols[2]:
        st.markdown("**Slides**")
        for sid, title in links.slides:
            st.markdown(f"- `{sid}` {md(title)}")
        if not links.slides:
            st.caption("Not shown on any slide.")
    if links.missing_ids:
        st.warning(f"Ids in the matrix that resolve to nothing (data error): {', '.join(links.missing_ids)}")
