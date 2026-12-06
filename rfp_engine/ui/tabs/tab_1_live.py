"""Run tab 1 · Live: the stage progress strip and the agent conversation feed.

While the run is going, the tab reloads every few seconds. Stages are shown as "NN Title" (e.g. "05 Value model").
"""

from __future__ import annotations

import re
from functools import cache
from typing import Any

import streamlit as st

from rfp_engine.registry import AGENTS as AGENT_TITLES
from rfp_engine.registry import STAGE_BY_ID, stage_label
from rfp_engine.ui import data, glossary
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
# objection_resolved action -> label colour (the label text says what it is; a planned fix is not yet verified)
ANSWER_COLOURS = {"fixed": "blue", "rebutted": "violet"}
# the critics narrate "PARTNER review, round 0": a 0-based counter, while gate rounds and OBJ ids count from 1
CRITIC_ROUND = re.compile(r"^(?P<who>\w+) review, round (?P<n>\d+)$")
FEED_TYPES = {"agent_message", "objection_raised", "objection_resolved", "gate_decision", "warning", "error", "check_result",
              "run_started", "run_finished", "stage_cached"}
# legend: what each feed label means (the label word carries the meaning; colour only repeats it)
FEED_KINDS = "\n".join(f"- {line}" for line in (
    "**Objection** · a problem raised at the gate: [severity] raised by → target: finding.",
    "**Failed check · severity** · a code check (D1-D12) that failed. Passed checks are not listed.",
    f"**{glossary.name('objection_status', 'fixed')}** · {glossary.meaning('objection_status', 'fixed')}",
    f"**{glossary.name('objection_status', 'rebutted')}** · {glossary.meaning('objection_status', 'rebutted')}",
    "**Gate · decision** · the QA result for that round.",
    ("**Warning** · self-repair (re-asking once), text trimmed to fit, or a problem left after repair "
     "('remain after repair', 'still unverified'); QA checks catch those."),
    "**Error** · something broke.",
))
LEGEND_EXTRA = [
    ("QA round", f"{glossary.meaning('term', 'round')} Gate rounds count from 1."),
    ("'review, round 0'", "Critics count from 0: 'PARTNER review, round 0' belongs to Gate round 1 (marked in the feed)."),
    ("N/M passed", "Code checks passed this round. D5 counts once per client constraint (D5:C-01, ...)."),
    ("Rounded numbers", "Feed numbers are rounded, so $15M here can be $14.8M on the Value tab."),
    ("Times", "Shown in UTC."),
    ("LLM call line", "role · model · tokens in→out · cost · 'cache' = LLM cache hit ($0)."),
]


# id prefixes that show up in the feed (the full list is on the Glossary page)
FEED_IDS = ["R-", "K-", "C-", "P-", "LV-", "COST-", "EV-", "EV-K-", "CL-", "SL-", "OBJ-", "DECK", "CALC:"]


@st.fragment(run_every=REFRESH_SECONDS)
def _live_auto(run_id: str) -> None:
    run = data.load_run(run_id)
    if not run.is_running:
        st.rerun(scope="app")  # finished: refresh header and every tab once
    _live_body(run)


def legend() -> None:
    """The tab's "How to read this tab" box."""
    glossary.legend("stage_status", "agent", "severity", "gate", "raised_by", "route", "check", "tier", "id_prefix",
                    intro="Top: one badge per stage (hover for what it does). Below: what the agents said.\n\n"
                          f"Feed labels (the word says it, colour only repeats it):\n\n{FEED_KINDS}",
                    extra=[*LEGEND_EXTRA, ("Other ids", "Every id prefix is on the Glossary page (sidebar).")],
                    keys={"id_prefix": FEED_IDS})


def render(run: RunData) -> None:
    """Stage timeline and agent conversation feed; auto-refreshes every 2 s while the run is going."""
    legend()  # outside the auto-refresh fragment, so an open legend stays open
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
            st.markdown(f"{_feed_text(ev.type, ev.message, ev.data, ev.stage)}  \n"
                        f":gray[:small[{name} · {stage_label(ev.stage or 'run', str(ev.data.get('step', '')))} · {ev.ts[11:19]} UTC]]")


def _stage_strip(run: RunData) -> None:
    stages = data.stage_timeline(run)
    if not stages:
        st.info("Waiting for the first stage to start.")
        return
    finished = sum(s.status in ("done", "cached", "skipped") for s in stages)
    text = f"{finished} stages finished so far" if run.is_running else f"{finished} of {len(stages)} stages finished"
    reused = sum(s.status == "cached" for s in stages)
    if reused:
        text += f" ({reused} {glossary.name('stage_status', 'cached').lower()})"
    st.progress(finished / len(stages), text=text)
    strip = st.container(horizontal=True, gap="small")
    with strip:
        for s in stages:
            colour, icon = STAGE_BADGES[s.status]
            st.badge(stage_label(s.name), color=colour, icon=icon, help=_stage_help(s))
    rounds = len(run.gate_history) or sum(e.type == "gate_decision" for e in run.events)
    if rounds:
        cap = f" (max {run.config.max_qa_rounds})" if run.config else ""
        st.caption(f"QA ran {rounds} round{'s' if rounds != 1 else ''}{cap}. Stages repeat in each round; each badge shows once.")


@cache
def _what_it_does(stage_id: str) -> str:
    """One sentence on what a stage does, from its module docstring (empty if unknown)."""
    s = STAGE_BY_ID.get(stage_id)
    if s is None:
        return ""
    try:
        from rfp_engine.diagram import what_it_does
        return what_it_does(s).replace("\\|", "|")
    except Exception:  # noqa: BLE001 - a tooltip must never break the tab
        return ""


def _stage_help(s: data.StageState) -> str:
    """Badge tooltip: status in plain words, the owning agent and what the stage does."""
    reg = STAGE_BY_ID.get(s.name)
    agent = AGENT_TITLES.get(reg.agent if reg else s.agent) or AGENTS.get(s.agent, (s.agent,))[0]
    lines = [f"**{glossary.name('stage_status', s.status)}** · {glossary.meaning('stage_status', s.status)}", agent,
             _what_it_does(s.name)]
    return md("  \n".join(line for line in lines if line))


def _feed_text(ev_type: str, message: str, payload: dict[str, Any], stage: str | None = None) -> str:
    message = md(message)
    if ev_type == "objection_raised":
        return f":orange[**Objection**] {message}"
    if ev_type == "objection_resolved":
        action = str(payload.get("action") or payload.get("status") or "")  # older runs record "status"
        label = glossary.name("objection_status", action) if action else "Answered"
        return f":{ANSWER_COLOURS.get(action, 'gray')}[**{label}**] {message}"
    if ev_type == "gate_decision":
        decision = str(payload.get("decision", ""))
        colour = GATE_COLOURS.get(decision, "gray")
        return f":{colour}[**Gate · {glossary.name('gate', decision)}**] {message}" if decision else f":gray[**Gate**] {message}"
    if ev_type == "error":
        return f":red[**Error**] {message}"
    if ev_type == "check_result":
        if payload.get("passed") is True:
            return f":green[**Check passed**] {message}"
        sev = str(payload.get("severity", ""))
        return f":orange[**Failed check{f' · {sev}' if sev else ''}**] {message}"
    if ev_type == "warning":
        return f":orange[**Warning**] {message}"
    if ev_type == "llm_call":
        return f":gray[{message}]"
    m = CRITIC_ROUND.match(message) if stage == "13_critique" else None
    if m:
        return f"{message} :gray[(= QA round {int(m['n']) + 1})]"
    return message
