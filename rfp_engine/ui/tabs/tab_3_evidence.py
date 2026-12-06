"""Run tab 3 · Evidence: the evidence register from stage 04 (accepted and rejected sources) and the accepted evidence items."""

from __future__ import annotations

from collections import Counter
from typing import Any

import pandas as pd
import streamlit as st

from rfp_engine.core.format import value as fmt_value
from rfp_engine.ui.data import RunData
from rfp_engine.ui.helpers import hbar, md, not_yet, table


def render(run: RunData) -> None:
    """Evidence register (accepted + rejected) with filters, counts and per-source detail; accepted evidence items."""
    sources = run.sources
    if not sources:
        not_yet("The evidence register", "04_evidence")
        return
    counts = Counter(s.status for s in sources)
    c = st.columns(4)
    c[0].metric("Sources considered", len(sources))
    c[1].metric("Accepted", counts.get("accepted", 0))
    c[2].metric("Rejected", counts.get("rejected", 0))
    c[3].metric("Evidence items", len(run.evidence))
    reasons = Counter(r for s in sources for r in s.reject_reasons)
    f = st.columns(3)
    status_f = f[0].multiselect("Status", sorted(counts), default=sorted(counts))
    tier_f = f[1].multiselect("Tier", sorted({s.tier for s in sources}), default=sorted({s.tier for s in sources}))
    reason_f = f[2].multiselect("Reject reason", sorted(reasons), help="Empty = any reason")
    shown = [s for s in sources if s.status in status_f and s.tier in tier_f and (not reason_f or set(reason_f) & set(s.reject_reasons))]
    left, right = st.columns([3, 1], gap="large")
    with left:
        table(pd.DataFrame([{"id": s.id, "status": s.status, "tier": s.tier, "publisher": s.publisher, "title": s.title,
                                    "year": s.published_year, "reasons": ", ".join(s.reject_reasons), "url": s.url} for s in shown]),
                     hide_index=True, width="stretch", column_config={"url": st.column_config.LinkColumn("url")})
    with right:
        if reasons:
            st.markdown("**Rejection reasons**")
            st.altair_chart(hbar(pd.Series(reasons), "sources"), width="stretch")
    st.subheader(f"Source detail ({len(shown)})")
    ev_by_source: dict[str, list[Any]] = {}
    for e in run.evidence:
        ev_by_source.setdefault(e.source_id, []).append(e)
    for s in shown[:60]:
        with st.expander(md(f"{s.id} · {s.status} · {s.tier} · {s.title}")):
            st.markdown(md(f"**{s.publisher}** ({s.published_year or 'year unknown'}) · found via {s.found_via} for "
                            f"{', '.join(s.found_by_question_ids) or '-'} · fetched: {'yes' if s.fetched else 'no'}"))
            st.markdown(f"[{md(s.url)}]({s.url})")
            st.markdown(f"*Rationale:* {md(s.rationale)}")
            for e in ev_by_source.get(s.id, []):
                st.markdown(md(f"> {e.quote}\n\n`{e.id}` {e.metric}: **{fmt_value(e.value, e.unit, run.currency)}** "
                                f"· match {e.quote_match} · {e.support}"))
    if len(shown) > 60:
        st.caption(f"Showing the first 60 of {len(shown)} sources; narrow the filters to see others.")
    st.subheader("Accepted evidence items")
    table(pd.DataFrame([{"id": e.id, "source": e.source_id, "tier": e.tier, "metric": e.metric, "value": e.value, "unit": e.unit,
                                "range": f"{e.range_low} to {e.range_high}" if e.range_low is not None else "", "geography": e.geography,
                                "year": e.year, "support": e.support, "vendor": e.vendor_reported, "quote": e.quote} for e in run.evidence]),
                 hide_index=True, width="stretch")
