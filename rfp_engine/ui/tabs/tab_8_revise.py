"""Run tab 8 · Revise: start a revision run from a change request; for a revision run, show what changed."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from rfp_engine.registry import stage_label
from rfp_engine.ui import data, glossary, launcher
from rfp_engine.ui.data import RunData
from rfp_engine.ui.helpers import md, render_items, table
from rfp_engine.ui.shell import start_and_open

DIFF_KEYS = ("added", "removed", "modified")
KNOWN_KEYS = {*DIFF_KEYS, "impacted_stages", "reused_stages", "slide_changes"}
REV_ROUNDS_HELP = ("Round cap for the revision. Defaults to this run's. Still failing at the cap = sent with open issues. "
                   "Each extra round costs up to about $2.50-3 on the default models "
                   "(less on dev, or when only slides or rebuttals are redone).")
REV_BUDGET_HELP = "Hard stop in USD for the revision: it stops there. Defaults to this run's budget cap."
RECOMPUTED_HELP = "Stages that ran again because their inputs changed. QA stages 12-16 always re-run, so they are not listed."
# column label and tooltip for the requirement-change and slide-change tables
DIFF_COLUMNS = {
    "kind": ("kind", "What changed: kpi, constraint, scope_area, requirement or deliverable."),
    "old_id": ("old id", "The item's id in the parent run."),
    "new_id": ("new id", "The item's id in this run. Ids are re-assigned per run, so they can differ."),
    "name": ("name", "The item, matched across runs by its name (≥ 80% similar)."),
    "changes": ("changes", "Each changed field: old → new."),
}
SLIDE_COLUMNS = {
    "slide": ("slide", "Slide id in this deck (in the parent deck for a dropped slide). Ids aren't stable across runs."),
    "status": ("status", glossary.help_text("slide_change")),
    "old_title": ("parent title", "The slide's headline in the parent run."),
    "new_title": ("new title", "The slide's headline in this run."),
}


def legend() -> None:
    """The tab's "How to read this tab" box."""
    glossary.legend(
        "revision_diff", "slide_change",
        intro=f"**{glossary.name('term', 'revision')}**: {glossary.meaning('term', 'revision')} The finished run is its **parent**.\n\n"
              "It keeps the parent's RFP and models, reuses its evidence pack and adds a What changed slide. "
              "Max QA rounds and budget cap start at the parent's; you can change them.",
        extra=[
            ("Added / Removed / Modified", "Changes to the client's requirements (KPIs, constraints, scope, requirements), not to slides."),
            ("changes", "Field: old → new, e.g. 'target: 97 → 92'."),
            ("old id / new id", "The item's id in the parent run and in this run. Ids can differ between runs."),
            ("Recomputed", RECOMPUTED_HELP),
            (glossary.name("cache", "stage_reuse"), glossary.meaning("cache", "stage_reuse")),
            ("Same slide id twice", "A heavily rewritten slide shows as Dropped (parent title) + New (new title)."),
            ("Request a revision", "Starts a new child run from this one. This run is not changed."),
        ])


def render(run: RunData) -> None:
    """Legend; for revision runs, what changed; then the form to start a revision of this run."""
    legend()
    diff = run.get("01_revision_diff")
    if run.manifest and run.manifest.parent_run_id:
        st.info(f"This run revises `{run.manifest.parent_run_id}` (its parent run).", icon=":material/history:")
        if run.config and run.config.change_request:
            with st.expander("Change request applied in this run", expanded=True):
                st.markdown(md(run.config.change_request))
    if diff is not None:
        _revision_diff(diff)
    st.subheader("Request a revision")
    st.caption("Starts a new child run of this one with your change request. This run stays as it is.")
    if run.is_running:
        st.caption("Wait for this run to finish before revising it.")
    hint = data.revision_hint(run)
    cr = st.text_area("Change request", value=hint, height=220, key=f"cr_{run.run_id}",
                      placeholder="e.g. The budget cap is now lower; add a new workstream for ...",
                      help="Pre-filled with the example RFP's sample change request. Edit it before starting." if hint else None)
    options = _revision_options(run)
    if st.button("Start revision", type="primary", icon=":material/edit_note:", disabled=run.is_running):
        start_and_open(lambda: launcher.start_revision(run.run_id, cr or "", options))


def shown_limits(parent: dict[str, Any]) -> dict[str, Any]:
    """The parent's rounds / budget as the form shows them: clamped to the UI bounds (a CLI run may be outside)."""
    return {"max_qa_rounds": min(max(int(parent["max_qa_rounds"]), 1), launcher.MAX_QA_ROUNDS_UI),
            "max_cost_usd": max(float(parent["max_cost_usd"]), launcher.MIN_BUDGET_USD)}


def changed_limits(picked: dict[str, Any], shown: dict[str, Any]) -> dict[str, Any]:
    """Only the values the user moved off the form's default, so an untouched form inherits the parent's exact limits."""
    return {k: v for k, v in picked.items() if v != shown[k]}


def _revision_options(run: RunData) -> dict[str, Any]:
    """Max QA rounds and budget cap for the revision, defaulting to this (parent) run's settings."""
    base = launcher.default_limits()
    if run.config:
        base = {"max_qa_rounds": run.config.max_qa_rounds, "max_cost_usd": run.config.max_cost_usd}
    shown = shown_limits(base)
    left, right = st.columns(2)
    with left:
        rounds = st.slider("Max QA rounds", 1, launcher.MAX_QA_ROUNDS_UI, shown["max_qa_rounds"],
                           key=f"rev_rounds_{run.run_id}", help=md(REV_ROUNDS_HELP))
    with right:
        budget = st.number_input("Budget cap (USD)", min_value=launcher.MIN_BUDGET_USD, step=1.0,
                                 value=shown["max_cost_usd"], key=f"rev_budget_{run.run_id}", help=md(REV_BUDGET_HELP))
    if shown != base:
        st.caption(f"This run used {base['max_qa_rounds']} rounds and a ${base['max_cost_usd']:g} cap. "
                   "The revision keeps them unless you change the fields.")
    st.caption("Models stay this run's: keeps the before/after comparison fair and lets the cache work.")
    return changed_limits({"max_qa_rounds": rounds, "max_cost_usd": budget}, shown)


def _plain(v: Any) -> str:
    """One field value for display: 5000000.0 -> "5,000,000", 97.0 -> "97", lists joined, None -> "none"."""
    if v is None or v == "":
        return "none"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, float):
        return f"{v:,.2f}".rstrip("0").rstrip(".")
    if isinstance(v, (list, tuple)):
        return ", ".join(_plain(x) for x in v) or "none"
    return str(v)


def format_changes(changes: Any) -> str:
    """The engine's ``{field: [old, new]}`` as "target: 97 → 92; amount: 5,000,000 → 4,000,000"."""
    if not isinstance(changes, dict):
        return _plain(changes)
    parts = []
    for field, val in changes.items():
        if isinstance(val, (list, tuple)) and len(val) == 2:
            parts.append(f"{field.replace('_', ' ')}: {_plain(val[0])} → {_plain(val[1])}")
        else:
            parts.append(f"{field.replace('_', ' ')}: {_plain(val)}")
    return "; ".join(parts)


def _constraint_text(name: Any) -> Any:
    head, _, rest = str(name).partition(" ")
    return rest if rest and head in glossary.GROUPS["constraint_kind"].entries else name


def _diff_table(items: list[Any], columns: dict[str, tuple[str, str]], status_group: str | None = None) -> None:
    """A diff list as a table with plain column names and tooltips (non-dict lists fall back to bullets)."""
    if not items or not all(isinstance(x, dict) for x in items):
        render_items(items)
        return
    df = pd.DataFrame(items)
    if "changes" in df.columns:
        df["changes"] = df["changes"].map(format_changes)
    if {"kind", "name"} <= set(df.columns):  # a constraint's match key is "<kind> <text>": show the text only
        df["name"] = [_constraint_text(n) if k == "constraint" else n for k, n in zip(df["kind"], df["name"])]
    if status_group and "status" in df.columns:
        df["status"] = df["status"].map(lambda s: glossary.name(status_group, s))
    df = df.map(lambda v: "" if v is None or (isinstance(v, float) and pd.isna(v)) else (v if isinstance(v, str) else _plain(v)))
    config = {k: st.column_config.TextColumn(lbl, help=md(tip)) for k, (lbl, tip) in columns.items() if k in df.columns}
    table(df, hide_index=True, width="stretch", column_config=config)


def _revision_diff(diff: dict[str, Any]) -> None:
    st.subheader("What changed in the client's requirements")
    st.caption("KPIs, constraints, scope and requirements: this run's reading of the RFP vs the parent's. Slide changes are below.")
    cols = st.columns(3)
    for col, key in zip(cols, DIFF_KEYS):
        with col:
            items = diff.get(key) or []
            st.markdown(f"**{glossary.name('revision_diff', key)}** ({len(items)})", help=glossary.meaning("revision_diff", key) or None)
            _diff_table(items, DIFF_COLUMNS)
    cols = st.columns(2)
    with cols[0]:
        st.markdown("**Recomputed (inputs changed)**", help=RECOMPUTED_HELP)
        render_items([stage_label(x) for x in diff.get("impacted_stages") or []])
    with cols[1]:
        st.markdown(f"**{glossary.name('cache', 'stage_reuse')} (inputs unchanged)**", help=glossary.meaning("cache", "stage_reuse"))
        render_items([stage_label(x) for x in diff.get("reused_stages") or []])
    st.markdown("**Slide changes** · parent deck vs this deck", help=glossary.help_text("slide_change"))
    _diff_table(diff.get("slide_changes") or [], SLIDE_COLUMNS, status_group="slide_change")
    extra = {k: v for k, v in diff.items() if k not in KNOWN_KEYS}
    if extra:
        with st.expander("Other diff fields"):
            st.json(extra)
