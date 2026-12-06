"""Run tab 8 · Revise: start a revision run from a change request; for a revision run, show what changed."""

from __future__ import annotations

from typing import Any

import streamlit as st

from rfp_engine.registry import stage_label
from rfp_engine.ui import data, launcher
from rfp_engine.ui.data import RunData
from rfp_engine.ui.helpers import md, render_items
from rfp_engine.ui.shell import start_and_open


def render(run: RunData) -> None:
    """Start a revision from a change request; for revision runs, show what changed."""
    diff = run.get("01_revision_diff")
    if run.manifest and run.manifest.parent_run_id:
        st.info(f"This run revises `{run.manifest.parent_run_id}`.")
        if run.config and run.config.change_request:
            with st.expander("Change request", expanded=True):
                st.markdown(md(run.config.change_request))
    if diff is not None:
        _revision_diff(diff)
    st.subheader("Request a revision")
    if run.is_running:
        st.caption("Wait for this run to finish before revising it.")
    cr = st.text_area("Change request", value=data.revision_hint(run), height=220, key=f"cr_{run.run_id}",
                      placeholder="e.g. The budget cap is now lower; add a new workstream for ...")
    if st.button("Start revision", type="primary", icon=":material/edit_note:", disabled=run.is_running):
        start_and_open(lambda: launcher.start_revision(run.run_id, cr or ""))


def _revision_diff(diff: dict[str, Any]) -> None:
    st.subheader("What changed")
    cols = st.columns(3)
    for col, key in zip(cols, ("added", "removed", "modified")):
        with col:
            items = diff.get(key) or []
            st.markdown(f"**{key.title()}** ({len(items)})")
            render_items(items)
    cols = st.columns(2)
    with cols[0]:
        st.markdown("**Impacted stages (recomputed)**")
        render_items([stage_label(x) for x in diff.get("impacted_stages") or []])
    with cols[1]:
        st.markdown("**Reused stages (from cache)**")
        render_items([stage_label(x) for x in diff.get("reused_stages") or []])
    st.markdown("**Slide changes**")
    render_items(diff.get("slide_changes") or [])
    extra = {k: v for k, v in diff.items() if k not in {"added", "removed", "modified", "impacted_stages", "reused_stages", "slide_changes"}}
    if extra:
        with st.expander("Other diff fields"):
            st.json(extra)
