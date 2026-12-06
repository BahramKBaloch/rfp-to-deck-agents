"""Run tab 1 · Live: the stage progress strip and the agent conversation feed.

While the run is going, the tab reloads every few seconds. Stages are shown as "NN Title" (e.g. "05 Value model").
"""

from __future__ import annotations

from typing import Any

import streamlit as st

from rfp_engine.registry import stage_label
from rfp_engine.ui import data
from rfp_engine.ui.data import RunData
from rfp_engine.ui.helpers import GATE_COLOURS, REFRESH_SECONDS, md

FEED_LIMIT = 150
# event agent -> (display name, chat avatar icon)
AGENTS: dict[str, tuple[str, str]] = {
    "research": ("Research", ":material/travel_explore:"),
    "strategy": ("Strategy", ":material/account_tree:"),
    "qa": ("QA", ":material/fact_check:"),
    "value": ("Value", ":material/calculate:"),
    "render": ("Render", ":material/slideshow:"),
    "system": ("System", ":material/settings:"),
}
# stage status -> (badge colour, badge icon)
STAGE_BADGES: dict[str, tuple[str, str]] = {
    "done": ("green", ":material/check:"),
    "running": ("blue", ":material/progress_activity:"),
    "cached": ("violet", ":material/cached:"),
    "failed": ("red", ":material/error:"),
    "stopped": ("orange", ":material/stop_circle:"),
    "skipped": ("gray", ":material/skip_next:"),
}
FEED_TYPES = {"agent_message", "objection_raised", "objection_resolved", "gate_decision", "warning", "error", "check_result",
              "run_started", "run_finished", "stage_cached"}


@st.fragment(run_every=REFRESH_SECONDS)
def _live_auto(run_id: str) -> None:
    run = data.load_run(run_id)
    if not run.is_running:
        st.rerun(scope="app")  # finished: refresh header and every tab once
    _live_body(run)


def render(run: RunData) -> None:
    """Stage timeline and agent conversation feed; auto-refreshes every 2 s while the run is going."""
    if run.is_running:
        _live_auto(run.run_id)
    else:
        _live_body(run)


def _live_body(run: RunData) -> None:
    if run.is_running:
        st.caption(f"Live: refreshing every {REFRESH_SECONDS}s")
    _stage_strip(run)
    st.subheader("Agent conversation")
    opts = st.container(horizontal=True)
    show_llm = opts.toggle("Show LLM calls", value=False, key=f"live_llm_{run.run_id}")
    newest_first = opts.toggle("Newest first", value=True, key=f"live_order_{run.run_id}")
    types = FEED_TYPES | ({"llm_call"} if show_llm else set())
    feed = [e for e in run.events if e.type in types][-FEED_LIMIT:]
    if not feed:
        st.info("No agent messages yet." if run.is_running else "This run recorded no agent messages.")
        return
    for ev in reversed(feed) if newest_first else feed:
        name, avatar = AGENTS.get(ev.agent, (ev.agent.title(), ":material/smart_toy:"))
        with st.chat_message(name, avatar=avatar):
            st.markdown(f"{_feed_text(ev.type, ev.message, ev.data)}  \n:gray[:small[{name} · {stage_label(ev.stage or 'run', str(ev.data.get('step', '')))} · {ev.ts[11:19]}]]")


def _stage_strip(run: RunData) -> None:
    stages = data.stage_timeline(run)
    if not stages:
        st.info("Waiting for the first stage to start.")
        return
    finished = sum(s.status in ("done", "cached", "skipped") for s in stages)
    text = f"{finished} stages finished so far" if run.is_running else f"{finished} of {len(stages)} stages finished"
    st.progress(finished / len(stages), text=text)
    strip = st.container(horizontal=True, gap="small")
    with strip:
        for s in stages:
            colour, icon = STAGE_BADGES[s.status]
            st.badge(stage_label(s.name), color=colour, icon=icon, help=f"{s.status} · {AGENTS.get(s.agent, (s.agent,))[0]}")


def _feed_text(ev_type: str, message: str, payload: dict[str, Any]) -> str:
    message = md(message)
    if ev_type == "objection_raised":
        return f":orange[**Objection**] {message}"
    if ev_type == "objection_resolved":
        return f":green[**Resolved**] {message}"
    if ev_type == "gate_decision":
        colour = GATE_COLOURS.get(str(payload.get("decision", "")), "gray")
        return f":{colour}[**Gate**] {message}"
    if ev_type == "error":
        return f":red[**Error**] {message}"
    if ev_type in ("warning", "check_result"):
        return f":orange[**{'Warning' if ev_type == 'warning' else 'Check'}**] {message}"
    if ev_type == "llm_call":
        return f":gray[{message}]"
    return message
