"""Run tab 9 · Cost & trace: LLM spend by stage ("NN Title") and model, plus every logged LLM call."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from rfp_engine.registry import stage_label
from rfp_engine.ui import data
from rfp_engine.ui.data import RunData
from rfp_engine.ui.helpers import compact, duration, hbar, table


def render(run: RunData) -> None:
    """LLM spend aggregated by stage and model; every call in an expander."""
    calls = run.llm_calls
    if not calls:
        st.info("No LLM calls logged yet.")
        return
    c = st.columns(5)
    c[0].metric("Total cost", f"${sum(x.cost_usd for x in calls):.4f}")
    c[1].metric("Calls", len(calls))
    c[2].metric("Cache hits", f"{sum(x.cache_hit for x in calls)}/{len(calls)}")
    c[3].metric("Tokens in / out", f"{compact(sum(x.input_tokens for x in calls))} / {compact(sum(x.output_tokens for x in calls))}")
    c[4].metric("Model time", duration(sum(x.latency_s for x in calls)))
    by_stage = data.cost_table(calls)
    by_stage["stage"] = by_stage["stage"].map(stage_label)  # "05_value_model" -> "05 Value model"
    table(by_stage, hide_index=True, width="stretch", column_config={
        "cost_usd": st.column_config.NumberColumn("cost ($)", format="%.4f"),
        "avg_latency_s": st.column_config.NumberColumn("avg latency (s)", format="%.1f"),
        "total_latency_s": st.column_config.NumberColumn("total latency (s)", format="%.1f")})
    st.markdown("**Cost by stage ($)**")
    st.altair_chart(hbar(by_stage.groupby("stage", sort=False)["cost_usd"].sum(), "cost ($)", ".4f"), width="stretch")
    if run.manifest and run.manifest.models:
        with st.expander("Models by role"):
            table(pd.DataFrame(sorted(run.manifest.models.items()), columns=["role", "model"]), hide_index=True)
    with st.expander("All calls"):
        every_call = pd.DataFrame([x.model_dump() for x in calls])
        every_call["stage"] = every_call["stage"].map(stage_label)
        table(every_call, hide_index=True, width="stretch")
