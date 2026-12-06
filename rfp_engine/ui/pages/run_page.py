"""Runs page (Streamlit page script): pick a run in the sidebar, then see its header and the nine run tabs.

The selected run is kept in the URL (``?run=<run_id>``) and in session state, so it survives a visit to
another page. Each tab lives in its own module in ``ui/tabs/``; a failing tab shows its traceback without
breaking the others.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import cache

import streamlit as st
import yaml

from rfp_engine.core.runstore import ROOT
from rfp_engine.core.schemas.run import RunConfig, RunManifest
from rfp_engine.ui import data, glossary
from rfp_engine.ui.data import RunData
from rfp_engine.ui.helpers import GATE_COLOURS, REFRESH_SECONDS, duration, md
from rfp_engine.ui.launcher import PROFILES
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
             f":gray[:small[{'revision · ' if m.parent_run_id else ''}{_status_word(m.status)} · ${m.total_cost_usd:.2f} · "
             f"{m.created_at[:16].replace('T', ' ')} UTC]]"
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
    for tab, (label, view) in zip(st.tabs([label for label, _ in TABS]), TABS):
        with tab:
            # while the run is going every tab refreshes itself (the Live tab has its own faster refresh), so a tab
            # opened before its stage finished does not stay on "not available yet"; refreshing inside the tab keeps
            # the selected tab
            if run.is_running and label != "Live":
                _tab_auto(run.run_id, view)
            else:
                _render_tab(view, run)


TAB_REFRESH_SECONDS = 10  # slower than the Live tab: these tabs only change when a stage finishes


@st.fragment(run_every=TAB_REFRESH_SECONDS)
def _tab_auto(run_id: str, view: Callable[[RunData], None]) -> None:
    _render_tab(view, data.load_run(run_id))


def _render_tab(view: Callable[[RunData], None], run: RunData) -> None:
    try:
        view(run)
    except Exception as e:  # noqa: BLE001 - UI boundary: show the traceback in this tab, keep the others usable
        st.error(f"This tab failed to render: {e}")
        st.exception(e)


def _status_word(status: str) -> str:
    """Short run-status word for the badge and history, from the glossary: ``completed`` -> ``finished``."""
    word = glossary.name("run_status", status).removeprefix("Run ")
    return word[:1].lower() + word[1:]


def _gate_word(decision: str) -> str:
    """Short QA-result words from the glossary: ``pass`` -> ``passed``, ``force_exit`` -> ``sent with open issues``."""
    word = glossary.name("gate", decision).removesuffix(" QA")
    return word[:1].lower() + word[1:]


def _gate_round(run: RunData) -> int | None:
    """Number of the latest QA round that reached the gate (rounds count from 1)."""
    if run.gate_history:
        return run.gate_history[-1].round
    if run.manifest and run.manifest.gate_decisions:
        return len(run.manifest.gate_decisions)
    return None


def _gate_help(decision: str) -> str:
    rules = "; ".join(glossary.name("gate_rule", k).lower() for k in ("checks", "objections", "rubric"))
    return md(f"{glossary.meaning('gate', decision)}  \nPass needs all three: {rules}. "
              "Details on the QA tab.")


def _open_run(run_id: str) -> None:
    """Button callback: show another run (same as picking it in the sidebar)."""
    st.session_state[SELECTED_RUN] = run_id
    st.query_params["run"] = run_id


def render_header(run: RunData) -> None:
    """Client name, run status and QA result badges, revision link, Langfuse link, the run's settings and metrics."""
    st.title(md(data.client_name(run)))
    pills = st.container(horizontal=True, vertical_alignment="center")
    with pills:
        st.badge(f"Run: {_status_word(run.status)}", color=STATUS_COLOURS.get(run.status, "gray"),
                 help=md(f"{glossary.meaning('run_status', run.status)}  \nDeck quality is the QA result badge."))
        gate = data.gate_outcome(run)
        if gate:
            rnd, cap = _gate_round(run), run.config.max_qa_rounds if run.config else None
            where = f" (round {rnd} of {cap})" if rnd and cap else f" (round {rnd})" if rnd else ""
            st.badge(f"QA result: {_gate_word(gate)}{where}", color=GATE_COLOURS.get(gate, "gray"), help=_gate_help(gate))
        parent = run.manifest.parent_run_id if run.manifest else (run.config.parent_run_id if run.config else None)
        if parent:
            exists = (run.dir.parent / parent).is_dir()
            st.button(f"Revision of {parent}", icon=":material/history:", type="tertiary", key="open_parent_run",
                      on_click=_open_run, args=(parent,), disabled=not exists,
                      help=md(f"{glossary.meaning('term', 'revision')} Click to open the parent run."
                              + ("" if exists else " (Parent run folder not found here.)")))
        url = data.langfuse_url(run.manifest)
        if url:
            st.link_button("Langfuse trace", url, icon=":material/open_in_new:", type="tertiary",
                           help="Opens this run in Langfuse, an LLM tracing tool: every model call and gate score.")
        st.caption(f"Run `{run.run_id}`")
    _settings_line(run.config)
    if run.is_running:
        _header_metrics_auto(run.run_id)
    else:
        _header_metrics(run)


@cache
def _config_models() -> dict[str, dict[str, str]]:
    """Profile name -> role -> model, as config.yaml defines them today (empty if it can't be read)."""
    try:
        cfg = yaml.safe_load((ROOT / "config.yaml").read_text()) or {}
    except (OSError, yaml.YAMLError):
        return {}
    base = cfg.get("models", {}) or {}
    out = {"default": dict(base)}
    for p, spec in (cfg.get("profiles", {}) or {}).items():
        out[p] = {**base, **((spec or {}).get("models", {}) or {})}
    return out


def model_profile(models: dict[str, str]) -> str | None:
    """Which model profile a run used, by matching its models to config.yaml (``custom`` if none matches)."""
    if not models:
        return None
    known = _config_models()
    return next((p for p in PROFILES if known.get(p) == models), "custom")


def _profile_meaning(profile: str | None) -> str:
    if profile is None:
        return "Not recorded."
    return glossary.meaning("model_profile", profile)


def _settings_line(cfg: RunConfig | None) -> None:
    """One caption line with the settings that explain what the tabs show; ``-`` where an old run did not record one."""
    profile = model_profile(cfg.models) if cfg else None
    models = "-" if profile is None else glossary.name("model_profile", profile)
    rounds = str(cfg.max_qa_rounds) if cfg else "-"
    cap = f"${cfg.max_cost_usd:.2f}" if cfg else "-"
    mode = glossary.name("evidence_mode", cfg.evidence_mode) if cfg else "-"
    pack = f" `{cfg.evidence_pack_id}`" if cfg and cfg.evidence_pack_id else ""
    tips = [
        f"**Models**: {_profile_meaning(profile)} Per-role models are on the Cost & trace tab.",
        "**Max QA rounds**: the round cap. Still failing at the cap = sent with open issues.",
        "**Budget cap**: the run stops when its LLM spend reaches this.",
        f"**Evidence**: {glossary.meaning('evidence_mode', cfg.evidence_mode) if cfg else 'Not recorded.'}",
        "`-` = not recorded by this (older) run.",
    ]
    st.caption(md(f"Settings · Models: {models} · Max QA rounds: {rounds} · Budget cap: {cap} · Evidence: {mode}{pack}"),
               help=md("  \n".join(tips)))


@st.fragment(run_every=REFRESH_SECONDS)
def _header_metrics_auto(run_id: str) -> None:
    _header_metrics(data.load_run(run_id))


def _header_metrics(run: RunData) -> None:
    c = st.columns(4)
    cap = f" Budget cap: ${run.config.max_cost_usd:.2f}; the run stops if it reaches it." if run.config else ""
    c[0].metric("Cost so far", f"${data.run_cost(run):.2f}", help=md(f"LLM spend in USD so far.{cap}"))
    c[1].metric("LLM calls", data.llm_call_count(run),
                help=md(f"Model calls made, including {glossary.name('cache', 'llm_cache')}s "
                        f"({glossary.meaning('cache', 'llm_cache').rstrip('.')})."))
    c[2].metric("Elapsed", duration(data.elapsed_seconds(run)), help="Wall-clock time from start to finish (to now while running).")
    stages = data.stage_timeline(run)
    c[3].metric("Stages done", f"{sum(s.status in ('done', 'cached') for s in stages)}/{len(stages)}" if stages else "-",
                help="Stages finished or reused from the parent run. QA stages repeat each round but count once.")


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
