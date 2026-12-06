"""Run tab 9 · Cost & trace: LLM spend by stage ("NN Title") and model, plus every logged LLM call."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from rfp_engine.registry import stage_label
from rfp_engine.ui import data, glossary
from rfp_engine.ui.data import RunData
from rfp_engine.ui.helpers import compact, duration, hbar, md, table

CACHE_HITS = "LLM cache hits (free)"
METRIC_HELP = {
    "Total cost": "Sum of every logged LLM call, in USD as reported by OpenRouter. Cache hits cost 0. "
                  "The header's 'Cost so far' is rounded and can differ slightly.",
    "Calls": "Logged LLM calls, including cache hits and retries (a retry after invalid output is a second call).",
    CACHE_HITS: glossary.meaning("cache", "llm_cache") + " Not the same as stages reused from a parent run.",
    "Tokens in / out": "Prompt tokens sent / completion tokens received. Cache hits add 0.",
    "Model time": "Sum of every call's latency. Calls run in parallel, so this can be longer than the run's wall-clock time.",
}
# column label and tooltip, for the by-stage table and the "All calls" table
COLUMNS = {
    "stage": ("stage", "Pipeline stage that made the call."),
    "model": ("model", "Model id on OpenRouter (vendor/model)."),
    "role": ("role", "The job the model did; see 'Models by role'."),
    "calls": ("calls", "Number of LLM calls."),
    "cache_hits": ("LLM cache hits", glossary.meaning("cache", "llm_cache")),
    "cache_hit": ("LLM cache hit", glossary.meaning("cache", "llm_cache")),
    "input_tokens": ("tokens in", "Prompt tokens sent."),
    "output_tokens": ("tokens out", "Completion tokens received."),
    "provider": ("provider", "Who served the call behind OpenRouter (e.g. Anthropic, Azure). 'mock' in demo runs."),
    "prompt_name": ("prompt", "Which prompt template was used, e.g. 04_evidence.screen."),
    "prompt_hash": ("prompt hash", "Short hash of the prompt template file; same hash = same template version (variables differ per call)."),
    "attempts": ("attempts", ("1, or 2 when the answer didn't match the JSON schema and was re-asked. A code-rule repair "
                  "('re-asking once' warning) is logged as its own call with attempts 1.")),
    "step": ("step", "Sub-step inside the stage, e.g. search or screen."),
    "latency_s": ("latency (s)", "Seconds this call took."),
}


def legend() -> None:
    """The tab's "How to read this tab" box."""
    glossary.legend(
        "model_role", "cache",
        intro="What the LLM calls in this run cost: totals, then by stage and model. 'Trace' = the log of every call (bottom).",
        extra=list(METRIC_HELP.items()))


def _config(columns: list[str], **overrides: Any) -> dict[str, Any]:
    """Plain labels and tooltips for the columns present."""
    out: dict[str, Any] = {c: st.column_config.Column(COLUMNS[c][0], help=md(COLUMNS[c][1])) for c in columns if c in COLUMNS}
    return out | overrides


def render(run: RunData) -> None:
    """Legend, spend totals, spend by stage and model, models by role and every call."""
    legend()
    calls = run.llm_calls
    if not calls:
        st.info("No LLM calls logged yet.")
        return
    c = st.columns(5)
    c[0].metric("Total cost", f"${sum(x.cost_usd for x in calls):.4f}", help=md(METRIC_HELP["Total cost"]))
    c[1].metric("Calls", len(calls), help=md(METRIC_HELP["Calls"]))
    c[2].metric(CACHE_HITS, f"{sum(x.cache_hit for x in calls)}/{len(calls)}", help=md(METRIC_HELP[CACHE_HITS]))
    c[3].metric("Tokens in / out", f"{compact(sum(x.input_tokens for x in calls))} / {compact(sum(x.output_tokens for x in calls))}",
                help=md(METRIC_HELP["Tokens in / out"]))
    c[4].metric("Model time", duration(sum(x.latency_s for x in calls)), help=md(METRIC_HELP["Model time"]))
    by_stage = data.cost_table(calls)
    by_stage["stage"] = by_stage["stage"].map(stage_label)  # "05_value_model" -> "05 Value model"
    table(by_stage, hide_index=True, width="stretch", column_config=_config(
        list(by_stage.columns),
        cost_usd=st.column_config.NumberColumn("cost ($)", format="%.4f", help="LLM spend in USD."),
        avg_latency_s=st.column_config.NumberColumn("avg latency (s)", format="%.1f", help="Average seconds per call."),
        total_latency_s=st.column_config.NumberColumn("total latency (s)", format="%.1f", help="Sum of call seconds (calls overlap).")))
    st.markdown("**Cost by stage ($)**")
    st.altair_chart(hbar(by_stage.groupby("stage", sort=False)["cost_usd"].sum(), "cost ($)", ".4f"), width="stretch")
    if run.manifest and run.manifest.models:
        with st.expander("Models by role"):
            roles = pd.DataFrame([{"role": r, "job": glossary.meaning("model_role", r), "model": m} for r, m in sorted(run.manifest.models.items())])
            table(roles, hide_index=True, width="stretch", column_config={
                "role": st.column_config.Column("role", help="The job a model does; set in config.yaml."),
                "job": st.column_config.Column("what it does"),
                "model": st.column_config.Column("model", help="Model id on OpenRouter (vendor/model).")})
    with st.expander("All calls (trace)"):
        every_call = pd.DataFrame([x.model_dump() for x in calls])
        every_call["stage"] = every_call["stage"].map(stage_label)
        table(every_call, hide_index=True, width="stretch", column_config=_config(
            list(every_call.columns), cost_usd=st.column_config.NumberColumn("cost ($)", format="%.6f", help="LLM spend in USD.")))
