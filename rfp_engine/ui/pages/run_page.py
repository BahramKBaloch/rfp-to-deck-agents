"""Runs page (Streamlit page script): pick a run in the sidebar, then see its header and the nine run tabs.

The selected run is kept in the URL (``?run=<run_id>``) and in session state, so it survives a visit to
another page. Each tab lives in its own module in ``ui/tabs/``; a failing tab shows its traceback without
breaking the others.
"""

from __future__ import annotations

from collections.abc import Callable

import streamlit as st

from rfp_engine.core.schemas.run import RunManifest
from rfp_engine.ui import data
from rfp_engine.ui.data import RunData
from rfp_engine.ui.helpers import GATE_COLOURS, REFRESH_SECONDS, duration, md
from rfp_engine.ui.shell import NEW_RUN_PAGE, SELECTED_RUN
from rfp_engine.ui.tabs import (
    tab_1_live,
    tab_2_requirements,
    tab_3_evidence,
    tab_4_value,
    tab_5_qa,
    tab_6_traceability,
    tab_7_deck,
    tab_8_revise,
    tab_9_cost,
)

HISTORY_LIMIT = 12
# (tab label, render function) in display order
TABS: list[tuple[str, Callable[[RunData], None]]] = [
    ("Live", tab_1_live.render),
    ("Requirements", tab_2_requirements.render),
    ("Evidence", tab_3_evidence.render),
    ("Value", tab_4_value.render),
    ("QA", tab_5_qa.render),
    ("Traceability", tab_6_traceability.render),
    ("Deck", tab_7_deck.render),
    ("Revise", tab_8_revise.render),
    ("Cost & trace", tab_9_cost.render),
]
STATUS_COLOURS = {"running": "blue", "starting": "gray", "completed": "green", "failed": "red", "stopped": "orange", "incomplete": "gray",
                  "stalled": "red"}


# =========================================================================== sidebar: run picker and history


def _remember_pick() -> None:
    """Selectbox callback: remember the picked run and put it in the URL."""
    run_id = st.session_state["run_picker"]
    st.session_state[SELECTED_RUN] = run_id
    st.query_params["run"] = run_id


def run_picker() -> str | None:
    """Draw the run selector and recent-run list in the sidebar; return the selected run id (None when there are no runs).

    Priority: ``?run=`` in the URL, then the run picked earlier in this session, then the newest run.
    """
    url_run = st.query_params.get("run")
    if url_run:
        st.session_state[SELECTED_RUN] = url_run
    manifests = {m.run_id: m for m in data.list_run_manifests()}
    ids = list(manifests)
    current = st.session_state.get(SELECTED_RUN)
    if current and current not in manifests:
        ids.insert(0, current)  # just started: manifest not written yet
    if not ids:
        return None
    current = current or ids[0]
    st.session_state[SELECTED_RUN] = current
    st.session_state["run_picker"] = current  # seed the widget so the pick survives page switches
    st.query_params["run"] = current
    st.sidebar.selectbox("Run", ids, key="run_picker", format_func=lambda rid: _run_option_label(rid, manifests.get(rid)),
                         on_change=_remember_pick)
    lines = [f"{'**' if m.run_id == current else ''}{m.label or m.run_id}{'**' if m.run_id == current else ''}  \n"
             f":gray[:small[{m.status} · ${m.total_cost_usd:.2f} · {m.created_at[:16].replace('T', ' ')}]]"
             for m in list(manifests.values())[:HISTORY_LIMIT]]
    st.sidebar.markdown("**Recent runs**")
    st.sidebar.markdown(md("\n\n".join(lines)))
    if len(manifests) > HISTORY_LIMIT:
        st.sidebar.caption(f"Showing the newest {HISTORY_LIMIT} of {len(manifests)} runs.")
    return current


def _run_option_label(run_id: str, m: RunManifest | None) -> str:
    """Stable per run (status and cost change, so they live in the history list, not in the option label)."""
    if m is None:
        return run_id
    return f"{m.label or run_id} · {m.created_at[:16].replace('T', ' ')}"


# =========================================================================== main area: header and tabs


def render_run(run_id: str) -> None:
    """Header plus the nine run tabs."""
    run = data.load_run(run_id)
    if not run.exists:
        st.warning(f"Run folder for `{run_id}` not found yet. It appears once the engine starts writing.")
        return
    render_header(run)
    if run.errors:
        with st.expander(f"{len(run.errors)} file(s) could not be read", icon=":material/warning:"):
            for name, err in run.errors.items():
                st.markdown(f"- **{name}**: {md(err)}")
    for tab, (_, view) in zip(st.tabs([label for label, _ in TABS]), TABS):
        with tab:
            try:
                view(run)
            except Exception as e:  # noqa: BLE001 - UI boundary: show the traceback in this tab, keep the others usable
                st.error(f"This tab failed to render: {e}")
                st.exception(e)


def render_header(run: RunData) -> None:
    """Client name, status pill, cost, calls, elapsed, gate outcome, Langfuse link."""
    st.title(md(data.client_name(run)))
    pills = st.container(horizontal=True, vertical_alignment="center")
    with pills:
        st.badge(run.status, color=STATUS_COLOURS.get(run.status, "gray"))
        gate = data.gate_outcome(run)
        if gate:
            st.badge(f"gate: {gate}", color=GATE_COLOURS.get(gate, "gray"))
        if run.manifest and run.manifest.parent_run_id:
            st.badge(f"revision of {run.manifest.parent_run_id}", color="violet", icon=":material/history:")
        url = data.langfuse_url(run.manifest)
        if url:
            st.link_button("Langfuse trace", url, icon=":material/open_in_new:", type="tertiary")
        st.caption(f"Run `{run.run_id}`")
    if run.is_running:
        _header_metrics_auto(run.run_id)
    else:
        _header_metrics(run)


@st.fragment(run_every=REFRESH_SECONDS)
def _header_metrics_auto(run_id: str) -> None:
    _header_metrics(data.load_run(run_id))


def _header_metrics(run: RunData) -> None:
    c = st.columns(4)
    c[0].metric("Cost so far", f"${data.run_cost(run):.2f}")
    c[1].metric("LLM calls", data.llm_call_count(run))
    c[2].metric("Elapsed", duration(data.elapsed_seconds(run)))
    stages = data.stage_timeline(run)
    c[3].metric("Stages done", f"{sum(s.status in ('done', 'cached') for s in stages)}/{len(stages)}" if stages else "-")


def main() -> None:
    """Draw the Runs page."""
    run_id = run_picker()
    if run_id is None:
        st.title("Runs")
        st.info("No runs yet.")
        st.page_link(NEW_RUN_PAGE, label="Start a new run", icon=":material/add:")
        return
    render_run(run_id)


main()
