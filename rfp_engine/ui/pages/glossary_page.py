"""Glossary page (Streamlit page script): every code and label the run tabs show, in one place.

The terms come from ``rfp_engine/ui/glossary.py``, the same source the tabs' "How to read this tab" boxes use.
"""

from __future__ import annotations

import streamlit as st

from rfp_engine.ui import glossary


def _matches(group: str, query: str) -> list[str] | None:
    """Keys of ``group`` matching ``query`` (all keys if the group title matches; None if nothing matches)."""
    g = glossary.GROUPS[group]
    if not query or query in f"{group} {g.title} {g.intro}".lower():
        return list(g.entries)
    keys = [k for k, e in g.entries.items() if query in f"{k} {e.label} {e.meaning}".lower()]
    return keys or None


def main() -> None:
    """Draw the Glossary page."""
    st.title("Glossary")
    st.caption("What every code, status and id on the run tabs means. Each run tab also has a "
               "'How to read this tab' box with the terms it uses.")
    query = st.text_input("Filter", placeholder="e.g. T1, force_exit, LV-, fix planned", key="glossary_filter").strip().lower()
    shown = 0
    for group in glossary.GROUPS:
        keys = _matches(group, query)
        if keys is not None:
            glossary.render_group(group, keys)
            shown += 1
    if not shown:
        st.caption("No term matches that filter.")


main()
