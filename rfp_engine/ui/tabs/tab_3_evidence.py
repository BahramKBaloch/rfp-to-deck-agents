"""Run tab 3 · Evidence: the evidence register from stage 04 (accepted and rejected sources) and the accepted evidence items.

A "How to read this tab" legend explains tiers, statuses, reject reasons and the other codes; the research
questions (Q- ids, from stage 03) are listed so "found for Q-02" can be looked up.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

import pandas as pd
import streamlit as st

from rfp_engine.core.format import value as fmt_value
from rfp_engine.ui import glossary
from rfp_engine.ui.data import RunData
from rfp_engine.ui.helpers import hbar, md, not_yet, table

_IDS = ("SRC-", "EV-", "EV-K-", "Q-")
_CONTEXT_TIERS = {"T3", "T4"}  # D11: may not size a lever on their own


def _legend() -> None:
    ids = [glossary.id_row(p) for p in _IDS]
    extra = ids + [
        ("vendor", glossary.meaning("term", "vendor_reported")),
        ("fetched", ("yes = page text was stored. no = not loaded (failed, paywalled, or skipped as a duplicate), so the tier "
                     "is only a guess.")),
        ("FOUNDATIONAL:", "Rationale prefix: an older classic study, exempt from the 8-year 'stale' rule."),
        ("tier guessed from domain", "Never screened: T1 for .gov/.edu-style sites, else T4."),
        ("caveats", "Limits on a figure, noted at extraction (e.g. partial support, different segment)."),
    ]
    glossary.legend("tier", "source_status", "reject_reason", "found_via", "quote_match", "support", extra=extra,
                    intro="Stage 04 searched the web, screened each page and kept a figure only if code found its quote in the page.")


def _questions(run: RunData) -> dict[str, Any]:
    tree = run.get("03_issue_tree")
    return {q.id: q for q in tree.research_questions} if tree is not None else {}


def _url(u: str) -> str | None:
    return u if u.startswith(("http://", "https://")) else None  # client://rfp is not a link


def render(run: RunData) -> None:
    """Evidence register (accepted + rejected) with filters, counts and per-source detail; accepted evidence items."""
    _legend()
    sources = run.sources
    if not sources:
        not_yet("The evidence register", "04_evidence")
        return
    counts = Counter(s.status for s in sources)
    t0 = sum(1 for e in run.evidence if e.tier == "T0")
    c = st.columns(4)
    c[0].metric("Sources considered", len(sources), help="Every page the search found, kept or not (SRC- ids). SRC-000 = the RFP.")
    c[1].metric("Accepted", counts.get("accepted", 0), help="Sources kept. This counts pages; one page can give several figures.")
    c[2].metric("Rejected", counts.get("rejected", 0), help="Sources dropped. See the reasons chart.")
    c[3].metric("Evidence items", len(run.evidence),
                help=f"Verified figures: {len(run.evidence) - t0} web figures + {t0} client baselines (EV-K-, T0). "
                     "The Live feed's 'verified benchmark figures' counts web figures only.")
    _mode_caption(run)
    questions = _questions(run)
    if questions:
        with st.expander(f"Research questions (Q- ids) · {len(questions)}"):
            table(pd.DataFrame([{"id": q.id, "question": q.question, "benchmark wanted": q.metric, "KPIs": ", ".join(q.kpi_ids)}
                                for q in questions.values()]), hide_index=True, width="stretch")
    reasons = Counter(r for s in sources for r in s.reject_reasons)
    tiers = sorted({s.tier for s in sources})
    f = st.columns(3)
    status_f = f[0].multiselect("Status", sorted(counts), default=sorted(counts), help=glossary.help_text("source_status", sorted(counts)))
    tier_f = f[1].multiselect("Tier", tiers, default=tiers, format_func=lambda t: glossary.label("tier", t),
                              help=glossary.help_text("tier", tiers))
    reason_f = f[2].multiselect("Reject reason", sorted(reasons), format_func=lambda r: glossary.label("reject_reason", r),
                                help="Empty = any reason.  \n" + glossary.help_text("reject_reason", sorted(reasons)))
    shown = [s for s in sources if s.status in status_f and s.tier in tier_f and (not reason_f or set(reason_f) & set(s.reject_reasons))]
    left, right = st.columns([3, 1], gap="large")
    with left:
        table(pd.DataFrame([{"id": s.id, "status": s.status, "tier": glossary.label("tier", s.tier), "publisher": s.publisher,
                             "title": s.title, "year": s.published_year,
                             "reasons": ", ".join(glossary.name("reject_reason", r) for r in s.reject_reasons), "url": _url(s.url)}
                            for s in shown]),
              hide_index=True, width="stretch", column_config={
                  "id": st.column_config.TextColumn("id", help=glossary.meaning("id_prefix", "SRC-")),
                  "status": st.column_config.TextColumn("status", help=glossary.help_text("source_status", sorted(counts))),
                  "tier": st.column_config.TextColumn("tier", help=glossary.GROUPS["tier"].intro),
                  "reasons": st.column_config.TextColumn("reject reasons", help="Why it was dropped. Codes in 'How to read this tab'."),
                  "url": st.column_config.LinkColumn("url", help="Blank for SRC-000: the RFP itself.")})
    with right:
        if reasons:
            st.markdown("**Rejection reasons**")
            st.caption("One source can have several reasons.")
            named = pd.Series({glossary.name("reject_reason", r): n for r, n in reasons.items()})
            st.altair_chart(hbar(named, "sources with this reason"), width="stretch")
    st.subheader(f"Source detail ({len(shown)})")
    ev_by_source: dict[str, list[Any]] = {}
    for e in run.evidence:
        ev_by_source.setdefault(e.source_id, []).append(e)
    for s in shown[:60]:
        with st.expander(md(f"{s.id} · {s.status} · {glossary.label('tier', s.tier)} · {s.title}")):
            _source_detail(run, s, ev_by_source.get(s.id, []), questions)
    if len(shown) > 60:
        st.caption(f"Showing the first 60 of {len(shown)} sources; narrow the filters to see others.")
    st.subheader("Accepted evidence items")
    st.caption("The only figures claims and slides may cite. EV-K- rows are the client's own baselines from the RFP (T0).")
    _evidence_table(run)


def _mode_caption(run: RunData) -> None:
    cfg = run.config
    if cfg is None:
        return
    mode = glossary.name("evidence_mode", cfg.evidence_mode)
    pack = f" `{cfg.evidence_pack_id}`" if cfg.evidence_pack_id else ""
    note = glossary.meaning("evidence_mode", cfg.evidence_mode)
    if cfg.evidence_mode == "frozen" and not cfg.evidence_pack_id and not cfg.parent_run_id:
        note = "No stored pack was available, so it searched the web live."
    st.caption(md(f"Evidence mode: **{mode}**{pack} · {note}"))


def _source_detail(run: RunData, s: Any, items: list[Any], questions: dict[str, Any]) -> None:
    qs = ", ".join(s.found_by_question_ids) or "-"
    st.markdown(md(f"**{s.publisher}** ({s.published_year or 'year unknown'}) · found via {glossary.name('found_via', s.found_via)} "
                   f"for {qs} · fetched: {'yes' if s.fetched else 'no'}"))
    for qid in s.found_by_question_ids:
        if qid in questions:
            st.caption(md(f"{qid}: {questions[qid].question}"))
    url = _url(s.url)
    st.markdown(f"[{md(s.url)}]({url})" if url else md(f"`{s.url}` (the RFP itself)"))
    if s.status == "accepted" and s.tier in _CONTEXT_TIERS:
        st.caption(md(f"{glossary.label('tier', s.tier)}: {glossary.meaning('tier', s.tier)} Can't size a lever alone (D11)."))
    st.markdown(f"*Rationale:* {md(s.rationale)}")
    if s.reject_reasons:
        st.markdown(md("*Rejected because:* " + "; ".join(f"{glossary.name('reject_reason', r)} ({glossary.meaning('reject_reason', r)})"
                                                         for r in s.reject_reasons)))
    for e in items:
        vendor = " · vendor-reported" if e.vendor_reported else ""
        st.markdown(md(f"> {e.quote}\n\n`{e.id}` {e.metric}: **{fmt_value(e.value, e.unit, run.currency)}** "
                       f"· match: {glossary.name('quote_match', e.quote_match)} · {glossary.name('support', e.support)}{vendor}"))
        if e.caveats:
            st.caption(md(f"Caveats: {e.caveats}"))


def _evidence_table(run: RunData) -> None:
    cur = run.currency
    rows = [{"id": e.id, "kind": glossary.id_label(e.id), "source": e.source_id, "tier": glossary.label("tier", e.tier),
             "question": e.question_id, "metric": e.metric, "value": fmt_value(e.value, e.unit, cur),
             "range": f"{fmt_value(e.range_low, e.unit, cur)} to {fmt_value(e.range_high, e.unit, cur)}"
             if e.range_low is not None and e.range_high is not None else "",
             "geography": e.geography, "year": e.year, "match": glossary.name("quote_match", e.quote_match),
             "support": glossary.name("support", e.support), "vendor": e.vendor_reported, "caveats": e.caveats, "quote": e.quote}
            for e in run.evidence]
    matches = sorted({e.quote_match for e in run.evidence})
    supports = sorted({e.support for e in run.evidence})
    table(pd.DataFrame(rows), hide_index=True, width="stretch", column_config={
        "id": st.column_config.TextColumn("id", help="EV- = web benchmark figure · EV-K- = client baseline from the RFP (T0)"),
        "kind": st.column_config.TextColumn("kind", help="What the id prefix means."),
        "source": st.column_config.TextColumn("source", help="The SRC- source it was quoted from."),
        "tier": st.column_config.TextColumn("tier", help=glossary.GROUPS["tier"].intro),
        "question": st.column_config.TextColumn("question", help="The Q- research question it answers (list above). Blank for T0."),
        "match": st.column_config.TextColumn("match", help=glossary.help_text("quote_match", matches)),
        "support": st.column_config.TextColumn("support", help=glossary.help_text("support", supports)),
        "vendor": st.column_config.CheckboxColumn("vendor", help=glossary.meaning("term", "vendor_reported")),
        "caveats": st.column_config.TextColumn("caveats", help="Limits on the figure, noted at extraction."),
        "quote": st.column_config.TextColumn("quote", help="Text quoted from the source; code found it there (exact or ≥ 92% match).")})
