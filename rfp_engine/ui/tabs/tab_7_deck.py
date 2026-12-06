"""Run tab 7 · Deck: download the rendered deck (stage 11), browse slide thumbnails and each slide's spec (stage 10)."""

from __future__ import annotations

import streamlit as st

from rfp_engine.agent_2_strategy.stage_10_slides.schema import Column, SlideSpec
from rfp_engine.ui.data import RunData
from rfp_engine.ui.helpers import md, not_yet


def render(run: RunData) -> None:
    """Downloads, thumbnail grid and per-slide spec."""
    dl = st.container(horizontal=True)
    with dl:
        for ext, mime in (("pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation"), ("pdf", "application/pdf")):
            path = run.deck_file(ext)
            if path:
                st.download_button(f"Download .{ext}", path.read_bytes(), file_name=f"{run.run_id}.{ext}", mime=mime, icon=":material/download:",
                                   on_click="ignore")
        for p in run.exports:
            st.download_button(p.name, p.read_bytes(), file_name=p.name, mime="text/csv", icon=":material/table:", on_click="ignore")
    thumbs = run.thumbnails
    spec = run.deck_spec
    if not thumbs and spec is None:
        not_yet("The deck", "11_render")
        return
    if thumbs:
        titles = {s.order: s.id for s in spec.slides} if spec else {}
        grid = st.columns(3)
        for i, p in enumerate(thumbs):
            grid[i % 3].image(str(p), caption=titles.get(i + 1, p.stem), width="stretch")
    else:
        st.info("Thumbnails not rendered yet.")
    if spec:
        st.subheader(md(f"{spec.title} · {len(spec.slides)} slides"))
        for s in spec.slides:
            with st.expander(md(f"{s.id} · {s.section} · {s.action_title}")):
                _slide_detail(s)


def _slide_detail(s: SlideSpec) -> None:
    cols = st.columns(2)
    for col, side, name in ((cols[0], s.left, "Left"), (cols[1], s.right, "Right")):
        with col:
            st.markdown(f"**{name}: {side.kind}** · {md(side.heading)}")
            st.markdown(md(_column_summary(side)))
    st.markdown(f"Archetype `{s.archetype}` · requirements {', '.join(s.requirement_ids) or '-'} · claims {', '.join(s.claim_ids) or '-'} "
                f"· evidence {', '.join(s.evidence_ids) or '-'}")
    for c in s.callouts:
        st.caption(f"{c.kind.replace('_', ' ')}: {md(c.text)}")
    if s.footnote:
        st.caption(f"Footnote: {md(s.footnote)}")
    if s.speaker_notes:
        st.caption(f"Notes: {md(s.speaker_notes)}")


def _column_summary(col: Column) -> str:
    lines = []
    for b in col.bullets:
        nums = "; ".join(f"{n.display} ← `{n.source}`" for n in b.numbers)
        lines.append(f"- {b.text}" + (f" ({nums})" if nums else ""))
    if col.chart:
        lines.append(f"- chart `{col.chart.type}` · {col.chart.title} · source `{col.chart.data_source}`")
    if col.table:
        lines.append(f"- table {len(col.table.rows)} rows × {len(col.table.headers)} cols")
    lines += [f"- card **{c.title}** ({c.tag}): {c.body}" for c in col.cards]
    return "\n".join(lines) or "_empty_"
