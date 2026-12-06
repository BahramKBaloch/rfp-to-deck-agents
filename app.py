"""RFP Engine demo UI (Streamlit).

    uv run streamlit run app.py

Reads only ``runs/<run_id>/`` (see ``rfp_engine/core/runstore.py``), so any recorded run can be browsed and
replayed without an API key. ``APP_PASSWORD`` (env or .env) enables a password gate.
Pages (sidebar): Runs · New run · Architecture · Glossary; their scripts are in ``rfp_engine/ui/pages/``.
"""

from __future__ import annotations

import streamlit as st
from dotenv import load_dotenv

from rfp_engine.core.runstore import ROOT
from rfp_engine.ui import shell

load_dotenv(ROOT / ".env")


def main() -> None:
    """Password gate, then the sidebar navigation runs the selected page."""
    st.set_page_config(page_title="RFP Engine", page_icon=":material/description:", layout="wide")
    if not shell.password_gate():
        st.stop()
    shell.navigation().run()


main()
