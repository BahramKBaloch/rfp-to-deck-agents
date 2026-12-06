"""Run tab 2 · Requirements: what stage 01 Intake extracted from the RFP, plus the stage 02 constraint review.

Shows the client profile, deliverable spec, KPI targets, constraints (with their check status), scope areas,
requirements, open questions and the quote-verification report. A "How to read this tab" legend explains the codes.
"""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from rfp_engine.core.format import money
from rfp_engine.core.format import value as fmt_value
from rfp_engine.ui import data, glossary
from rfp_engine.ui.data import RunData
from rfp_engine.ui.helpers import VERDICT_TINTS, bullets, md, not_yet, render_items, render_mapping, table

QUOTE_HELP = "The exact RFP words this item came from. Code checks they really are in the RFP."
_IDS = ("R-", "K-", "C-", "S-")


def _id_rows() -> list[tuple[str, str]]:
    return [glossary.id_row(p) for p in _IDS]


def _legend(run: RunData) -> None:
    rnd = run.qa_rounds[-1] if run.qa_rounds else None
    extra = _id_rows() + [
        ("quote", QUOTE_HELP),
        ("data gap", "The RFP gives no number for this baseline or target."),
        ("(relative)", "Target given as a % change on the baseline, not as a level."),
        ("direction", "up = higher is better · down = lower is better."),
        ("ambiguous", "Vague RFP wording; our reading is listed under Assumptions we will make."),
        ("check detail", "What check D5 found" + (f" in QA round {rnd} (latest)." if rnd else ".") +
         " A pass can be a warning or LLM-judged."),
        ("Conflicts / Ambiguities / Assumptions", "Stage 02 review of the constraints (LLM)."),
    ]
    revision = bool(run.config and run.config.parent_run_id)
    intro = ("What stage 01 Intake pulled out of the RFP. Every item keeps a **quote**: the exact RFP words, checked by code."
             + (" In this revision run, changed items quote the client's change request." if revision else ""))
    glossary.legend("constraint_kind", "constraint_check", "requirement_category", intro=intro, extra=extra)


def render(run: RunData) -> None:
    """Client profile, deliverable spec, KPIs, constraints with check status, scope, requirements, open questions."""
    _legend(run)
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
    table(_kpi_frame(run), hide_index=True, width="stretch", column_config={
        "id": st.column_config.TextColumn("id", help=glossary.meaning("id_prefix", "K-")),
        "baseline": st.column_config.TextColumn("baseline", help="Today's level, from the RFP. 'data gap' = not given."),
        "target": st.column_config.TextColumn("target", help="The level the client wants. '(relative)' = a % change on the baseline."),
        "direction": st.column_config.TextColumn("direction", help="up = higher is better · down = lower is better"),
        "quote": st.column_config.TextColumn("source quote", help=QUOTE_HELP)})
    _constraints_section(run)
    st.subheader("Scope areas")
    table(pd.DataFrame([{"id": s.id, "name": s.name, "items": ", ".join(s.items), "quote": s.source_quote} for s in ex.scope_areas]),
          hide_index=True, width="stretch", column_config={
              "id": st.column_config.TextColumn("id", help=glossary.meaning("id_prefix", "S-")),
              "quote": st.column_config.TextColumn("source quote", help=QUOTE_HELP)})
    st.subheader("Requirements")
    cats = sorted({r.category for r in ex.requirements})
    table(pd.DataFrame([{"id": r.id, "requirement": r.text, "category": glossary.name("requirement_category", r.category),
                         "scope area": r.scope_area_id, "must_have": r.must_have, "source quote": r.source_quote}
                        for r in ex.requirements]), hide_index=True, width="stretch", column_config={
        "id": st.column_config.TextColumn("id", help=glossary.meaning("id_prefix", "R-")),
        "category": st.column_config.TextColumn("category", help=glossary.help_text("requirement_category", cats)),
        "scope area": st.column_config.TextColumn("scope area", help="The S- scope area above it belongs to (blank = none)."),
        "must_have": st.column_config.CheckboxColumn("must have", help="Ticked = mandatory in the RFP wording; else nice-to-have."),
        "source quote": st.column_config.TextColumn("source quote", help=QUOTE_HELP)})
    cols = st.columns(2, gap="large")
    with cols[0]:
        st.subheader("Open questions")
        st.caption("Things the RFP leaves unclear, noted at intake.")
        bullets(ex.open_questions, "None recorded.")
        if ex.evaluation_criteria:
            st.markdown("**Evaluation criteria:** " + md("; ".join(ex.evaluation_criteria)))
    with cols[1]:
        st.subheader("Quote verification")
        report = run.get("01_intake_report")
        if report is None:
            st.caption("Intake report not written.")
        else:
            _quote_report(report)


# key -> (plain label, tooltip) for the 01_intake_report; unknown keys fall back to the generic renderer
_REPORT_METRICS: dict[str, tuple[str, str]] = {
    "quotes_total": ("Quotes checked", "Items whose RFP quote code looked up (KPIs, constraints, scope, requirements, deliverable)."),
    "quotes_checked": ("Quotes checked", "Items whose RFP quote code looked up."),
    "quotes_verified": ("Quotes found in RFP", "Found word for word (exact) or as a ≥ 92% near match (fuzzy)."),
    "requote_attempted": ("Re-quote retry", "Yes = some quotes failed, so the LLM was asked once to re-quote them."),
}
_REPORT_LISTS: dict[str, str] = {
    "unverified_item_ids": "Unverified items: their quote was not found in the RFP.",
    "unverified_quotes": "Unverified items: their quote was not found in the RFP.",
    "arithmetic_findings": "KPI maths that doesn't add up (baseline → target vs the stated change).",
    "kpi_arithmetic": "KPI maths: baseline → target and the change it implies.",
    "magnitude_fixes": "Numbers missing M/bn that code corrected.",
    "data_gaps": "Numbers the RFP doesn't give.",
    "deliverable_notes": "Notes on the deliverable spec.",
}
_SKIP = {"open_questions", "counts", "quote_verification_rate"}  # open questions are shown on the left


def _quote_report(report: dict[str, Any]) -> None:
    """The intake report with plain labels and tooltips; keys this tab doesn't know use the generic renderer."""
    known = {k for k in report if k in _REPORT_METRICS or k in _REPORT_LISTS or k in _SKIP or k == "quote_checks"}
    metrics = [(k, v) for k, v in report.items() if k in _REPORT_METRICS]
    if metrics:
        cols = st.columns(len(metrics))
        for col, (k, v) in zip(cols, metrics, strict=True):
            label, help_ = _REPORT_METRICS[k]
            shown = ("yes" if v else "no") if isinstance(v, bool) else v
            if k == "quotes_verified" and isinstance(report.get("quote_verification_rate"), (int, float)):
                shown = f"{v} ({report['quote_verification_rate']:.0%})"
            col.metric(label, md(shown), help=help_)
    checks = report.get("quote_checks")
    if checks:
        st.markdown("**Quote checks**")
        df = pd.DataFrame(checks)
        if "match" in df:
            df["match"] = df["match"].map(lambda m: glossary.name("quote_match", m) if m else "not found")
        table(df.astype(str), hide_index=True, width="stretch", column_config={
            "item_id": st.column_config.TextColumn("item", help="R-/K-/C-/S- id. DELIVERABLE = the deck spec."),
            "kind": st.column_config.TextColumn("kind", help="What sort of item it is."),
            "text": st.column_config.TextColumn("extracted as", help="What the LLM extracted for this item."),
            "quote": st.column_config.TextColumn("quote", help=QUOTE_HELP),
            "match": st.column_config.TextColumn("match", help=glossary.help_text("quote_match", ["exact", "fuzzy"])
                                                 + "  \n**not found** - quote not in the RFP"),
            "verified": st.column_config.TextColumn("verified", help="True = quote found in the RFP."),
            "requoted": st.column_config.TextColumn("re-quoted", help="True = the LLM retry replaced this quote.")})
    for k, v in report.items():
        if k in _REPORT_LISTS:
            st.markdown(f"**{k.replace('_', ' ').capitalize()}**")
            st.caption(_REPORT_LISTS[k])
            render_items(v if isinstance(v, list) else [v])
    counts = report.get("counts")
    if isinstance(counts, dict) and counts:
        st.caption(md("Extracted: " + " · ".join(f"{n} {k.replace('_', ' ')}" for k, n in counts.items())))
    rest = {k: v for k, v in report.items() if k not in known}
    if rest:
        render_mapping(rest)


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


def _check_details(run: RunData) -> dict[str, str]:
    """Constraint id -> "severity: detail" of its check in the latest QA round (same rows as ``constraint_check_status``)."""
    if not run.qa_rounds:
        return {}
    checks = run.checks(run.qa_rounds[-1])
    out = {t: f"{c.check_id} {c.severity}: {c.detail}"  # failed checks last, so a fail wins
           for c in sorted(checks, key=lambda c: not c.passed) if ":" not in c.check_id for t in c.target_ids}
    for chk in checks:
        if ":" in chk.check_id:
            out[chk.check_id.rpartition(":")[2]] = f"{chk.severity}: {chk.detail}"
    return out


def _constraints_section(run: RunData) -> None:
    ex = run.extraction
    st.subheader("Constraints")
    status = data.constraint_check_status(run)
    details = _check_details(run)
    rows = []
    for c in ex.constraints:
        params = {"amount": money(c.amount, c.currency or ex.client.currency) if c.amount is not None else "",
                  "period": f"{c.period_months} mo" if c.period_months else "", "months": f"{c.months} mo" if c.months else "",
                  "solution": c.solution, "metric": c.metric, "rule": c.rule}
        rows.append({"id": c.id, "kind": glossary.label("constraint_kind", c.kind), "constraint": c.text,
                     "parameters": ", ".join(f"{k}: {v}" for k, v in params.items() if v),
                     "check": status.get(c.id, "not checked"), "check detail": details.get(c.id, ""),
                     "ambiguous": c.is_ambiguous, "note": c.ambiguity_note, "quote": c.source_quote})
    df = pd.DataFrame(rows)
    if df.empty:
        st.caption("No constraints extracted.")
        return
    rnd = run.qa_rounds[-1] if run.qa_rounds else None
    kinds = sorted({c.kind for c in ex.constraints})
    table(df.style.map(_check_tint, subset=["check"]), hide_index=True, width="stretch", column_config={
        "id": st.column_config.TextColumn("id", help=glossary.meaning("id_prefix", "C-")),
        "kind": st.column_config.TextColumn("kind", help=glossary.help_text("constraint_kind", kinds)),
        "parameters": st.column_config.TextColumn("parameters", help="The values check D5 tests against (mo = months)."),
        "check": st.column_config.TextColumn("D5 check", help=(f"Latest QA round ({rnd}). " if rnd else "")
                                             + glossary.help_text("constraint_check")),
        "check detail": st.column_config.TextColumn("check detail", help="Severity and what D5 found. Read it: a pass can be a warning."),
        "ambiguous": st.column_config.CheckboxColumn("ambiguous", help="Vague RFP wording; see Assumptions we will make."),
        "note": st.column_config.TextColumn("note", help="Why the wording is vague."),
        "quote": st.column_config.TextColumn("source quote", help=QUOTE_HELP)})
    review = run.get("02_constraint_review")
    if review is not None:
        st.caption("Stage 02 review of the constraints (LLM):")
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
