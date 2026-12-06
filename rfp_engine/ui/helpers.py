"""Small rendering helpers and colours shared by the pages and the run tabs.

Every tab reads a ``RunData`` (see ``data.py``) and uses these helpers to show tables, bar charts and
"not available yet" notes in the same way.
"""

from __future__ import annotations

import re
from typing import Any

import altair as alt
import pandas as pd
import streamlit as st
from pandas.io.formats.style import Styler

from rfp_engine.registry import stage_label

REFRESH_SECONDS = 2  # how often a running run's header and Live tab reload
GATE_COLOURS = {"pass": "green", "revise": "orange", "force_exit": "red"}
# light tints for RAG cells; the verdict text itself carries the meaning (never colour alone)
VERDICT_TINTS = {"realistic": "#d7f0db", "stretch": "#fdebc4", "unrealistic": "#f7d2d2", "undeterminable": "#e9e9e9"}
SERIES_BLUE, TOTAL_GREY = "#257de0", "#4a4a4a"
ROW_PX, TABLE_MAX_PX = 35, 560
_DOLLAR = re.compile(r"(?<!\\)\$")


def md(text: object) -> str:
    """Escape ``$`` so currency amounts in run content are not rendered as LaTeX by Streamlit markdown."""
    return _DOLLAR.sub(r"\\$", str(text))


def table(df: pd.DataFrame | Styler, **kwargs: Any) -> None:
    """``st.dataframe`` sized to show every row (up to a cap) instead of a fixed 10-row viewport."""
    n = len(df.data) if isinstance(df, Styler) else len(df)
    st.dataframe(df, height=min(TABLE_MAX_PX, ROW_PX * (n + 1) + 3), **kwargs)


def hbar(series: pd.Series, label: str, fmt: str = "d") -> alt.Chart:
    """Horizontal bars sorted by value (largest on top), single series colour, value tooltip."""
    df = series.rename(label).rename_axis("item").reset_index()
    return (
        alt.Chart(df)
        .mark_bar(cornerRadiusEnd=3, color=SERIES_BLUE)
        .encode(y=alt.Y("item:N", sort="-x", title=None, axis=alt.Axis(labelOverlap=False, labelLimit=240)), x=alt.X(f"{label}:Q", title=label),
                tooltip=[alt.Tooltip("item:N"), alt.Tooltip(f"{label}:Q", format=fmt)])
        .properties(height=max(120, 26 * len(df)))
    )


def compact(n: float) -> str:
    """Short number for metrics: 1234567 -> "1.2M", 4500 -> "5k"."""
    return f"{n / 1e6:.1f}M" if n >= 1e6 else (f"{n / 1e3:.0f}k" if n >= 1e3 else f"{n:.0f}")


def duration(seconds: float | None) -> str:
    """Seconds as "1h 05m" or "3m 07s" ("-" when unknown)."""
    if seconds is None:
        return "-"
    s = int(seconds)
    return f"{s // 3600}h {s % 3600 // 60}m" if s >= 3600 else f"{s // 60}m {s % 60:02d}s"


def not_yet(what: str, stage: str) -> None:
    """Say that an artifact is missing and which stage writes it, e.g. "... (written by stage 05 Value model)"."""
    st.info(f"{what} is not available for this run yet (written by stage {stage_label(stage)}).", icon=":material/hourglass_empty:")


def bullets(items: list[str], empty: str) -> None:
    """Markdown bullet list, or the ``empty`` caption when there are no items."""
    if items:
        st.markdown(md("\n".join(f"- {x}" for x in items)))
    elif empty:
        st.caption(empty)


def render_items(items: list[Any]) -> None:
    """Show a list of strings as bullets, or a list of dicts as a table."""
    if not items:
        st.caption("None.")
    elif all(isinstance(x, dict) for x in items):
        table(pd.DataFrame(items).astype(str), hide_index=True, width="stretch")
    else:
        bullets([str(x) for x in items], "")


def render_mapping(report: dict[str, Any]) -> None:
    """Generic renderer for schema-less dict artifacts: scalars as metrics, lists as tables/bullets, rest as JSON."""
    scalars = {k: v for k, v in report.items() if isinstance(v, (int, float, str, bool)) or v is None}
    if scalars:
        cols = st.columns(min(4, len(scalars)))
        for i, (k, v) in enumerate(scalars.items()):
            cols[i % len(cols)].metric(k.replace("_", " "), md(v))
    for k, v in report.items():
        if k in scalars:
            continue
        st.markdown(f"**{k.replace('_', ' ')}**")
        if isinstance(v, list):
            render_items(v)
        else:
            st.json(v, expanded=False)
