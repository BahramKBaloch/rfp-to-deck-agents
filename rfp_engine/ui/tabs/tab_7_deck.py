"""Run tab 7 · Deck: download the rendered deck (stage 11), browse slide thumbnails and each slide's spec (stage 10)."""

from __future__ import annotations

import streamlit as st

from rfp_engine.agent_2_strategy.stage_10_slides.schema import Column, SlideSpec
from rfp_engine.agent_3_qa.stage_12_checks.index import LEDGER_SECTION, WHAT_CHANGED_SECTION, WHAT_CHANGED_TITLE
from rfp_engine.ui import glossary
from rfp_engine.ui.data import RunData
from rfp_engine.ui.helpers import md, not_yet

# ids a slide can show, explained with the shared glossary (same words as every other tab)
_IDS = ("SL-", "R-", "K-", "C-", "CL-", "EV-", "EV-K-", "CALC:", "ASSUMPTION:", "OBJ-")
EXPORT_HELP = {
    "evidence_register.csv": "Every web source considered, kept or rejected, with its tier and reject reasons.",
    "traceability.csv": "One row per RFP requirement: its claims, evidence, levers, initiatives and slides.",
}
WHAT_CHANGED_NOTE = ("Built by code in a revision run, not by the LLM. Left: what the client changed. "
                     "Right: how the proposal responds. It must pass the same QA checks.")
OPEN_ISSUES_NOTE = ("Added by stage 16 because QA hit the round cap (force_exit) with blocker/major objections still "
                    "open. Shows up to 5 blockers + 5 majors. Speaker notes list all: id (raised by, category) and the fix.")


def legend() -> None:
    """The tab's "How to read this tab" box."""
    glossary.legend(
        "archetype", "column_kind", "callout", "severity", "raised_by",
        intro="Top: the rendered slides in deck order. Below: one box per slide with what the slide is built from.\n\n"
              "Box title: **Slide N · SL-id · section · headline**. N is the position; the id is fixed (see SL- below).",
        extra=[
            ("Slide count", "Ghost deck plan + What changed slide (revisions only) + Open issues slide (force_exit with objections open)."),
            ("value ← source", glossary.meaning("term", "number_source")),
            *[glossary.id_row(p) for p in _IDS],
            ("What changed slide", f"{glossary.meaning('term', 'what_changed_slide')} Section 'Revision'."),
            ("Open issues slide", f"{glossary.meaning('term', 'open_issues_slide')} Section 'Open issues'."),
            ("[blocker] SL-07: …", "On the Open issues slide: severity, then the slide or item the objection is about."),
            ("OBJ-02-01 (partner, logic)", "Objection id (round 2, number 1), who raised it and its category (see the QA tab)."),
            ("Footnote / Speaker notes", "Footnote is printed on the slide. Speaker notes are for the presenter, not on the slide."),
            *[(name, text) for name, text in EXPORT_HELP.items()],
        ])


def render(run: RunData) -> None:
    """Legend, downloads, thumbnail grid and per-slide spec."""
    legend()
    dl = st.container(horizontal=True)
    with dl:
        for ext, mime in (("pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation"), ("pdf", "application/pdf")):
            path = run.deck_file(ext)
            if path:
                st.download_button(f"Download .{ext}", path.read_bytes(), file_name=f"{run.run_id}.{ext}", mime=mime, icon=":material/download:",
                                   on_click="ignore")
        for p in run.exports:
            st.download_button(p.name, p.read_bytes(), file_name=p.name, mime="text/csv", icon=":material/table:", on_click="ignore",
                               help=EXPORT_HELP.get(p.name))
    thumbs = run.thumbnails
    spec = run.deck_spec
    if not thumbs and spec is None:
        not_yet("The deck", "11_render")
        return
    if thumbs:
        ids = {s.order: s.id for s in spec.slides} if spec else {}
        grid = st.columns(3)
        for i, p in enumerate(thumbs):
            caption = f"Slide {i + 1} · {ids[i + 1]}" if i + 1 in ids else p.stem
            grid[i % 3].image(str(p), caption=caption, width="stretch")
    else:
        st.info("Thumbnails not rendered yet.")
    if spec:
        st.subheader(md(f"{spec.title} · {len(spec.slides)} slides"))
        st.caption(md(slide_count_note(run)))
        for s in spec.slides:
            with st.expander(md(f"Slide {s.order} · {s.id} · {s.section} · {s.action_title}")):
                _slide_detail(s)


def _is_what_changed(s: SlideSpec) -> bool:
    return s.section == WHAT_CHANGED_SECTION and s.action_title == WHAT_CHANGED_TITLE


def slide_count_note(run: RunData) -> str:
    """Where the slide count comes from, e.g. "13 slides = 11 planned in the ghost deck + 1 What changed + 1 Open issues"."""
    slides = run.deck_spec.slides if run.deck_spec else []
    what_changed = sum(1 for s in slides if _is_what_changed(s))
    open_issues = sum(1 for s in slides if s.section == LEDGER_SECTION)
    main = len(slides) - what_changed - open_issues
    ghost = run.get("09_ghost_deck")
    planned = len(ghost.slides) if ghost is not None else None
    parts = [f"{main} planned in the ghost deck" if planned == main else f"{main} main slides"]
    if what_changed:
        parts.append(f"{what_changed} What changed slide (revision)")
    if open_issues:
        parts.append(f"{open_issues} Open issues slide (QA hit the round cap)")
    if len(parts) > 1:
        return f"{len(slides)} slides = " + " + ".join(parts)
    return f"{len(slides)} slides, all planned in the ghost deck" if planned == main else f"{len(slides)} slides"


def _slide_detail(s: SlideSpec) -> None:
    if _is_what_changed(s):
        st.info(WHAT_CHANGED_NOTE, icon=":material/history:")
    elif s.section == LEDGER_SECTION:
        st.info(OPEN_ISSUES_NOTE, icon=":material/report:")
    cols = st.columns(2)
    for col, side, name in ((cols[0], s.left, "Left"), (cols[1], s.right, "Right")):
        with col:
            st.markdown(f"**{name}: {glossary.name('column_kind', side.kind)}** · {md(side.heading)}",
                        help=glossary.meaning("column_kind", side.kind) or None)
            st.markdown(md(_column_summary(side)))
    st.markdown(f"Layout **{glossary.name('archetype', s.archetype)}** (`{s.archetype}`) · RFP items {', '.join(s.requirement_ids) or '-'} "
                f"· claims {', '.join(s.claim_ids) or '-'} · evidence {', '.join(s.evidence_ids) or '-'}",
                help=glossary.meaning("archetype", s.archetype) or None)
    for c in s.callouts:
        st.caption(f"{glossary.name('callout', c.kind)}: {md(c.text)}", help=glossary.meaning("callout", c.kind) or None)
    if s.footnote:
        st.caption(f"Footnote (on the slide): {md(s.footnote)}")
    if s.speaker_notes:
        st.caption(f"Speaker notes (not on the slide): {md(s.speaker_notes)}")


def _column_summary(col: Column) -> str:
    lines = []
    for b in col.bullets:
        nums = "; ".join(f"{n.display} ← `{n.source}`" for n in b.numbers)
        lines.append(f"- {b.text}" + (f" ({nums})" if nums else ""))
    if col.chart:
        lines.append(f"- {glossary.name('chart_type', col.chart.type).lower()} chart (`{col.chart.type}`) · {col.chart.title} "
                     f"· data ← `{col.chart.data_source}`")
    if col.table:
        lines.append(f"- table {len(col.table.rows)} rows × {len(col.table.headers)} cols (cells show in the thumbnail and PPTX)")
    lines += [f"- card **{c.title}** ({c.tag}): {c.body}" for c in col.cards]
    return "\n".join(lines) or "_empty_"
