"""The app shell: password gate, the sidebar page list (Runs · New run · Architecture · Glossary) and moving between pages.

Each page is a Streamlit page script in ``ui/pages/``. The selected run lives in the URL (``?run=<run_id>``)
and in session state, so it survives a visit to another page and a browser reload.
"""

from __future__ import annotations

import hmac
import os
from collections.abc import Callable

import streamlit as st
from streamlit.navigation.page import StreamlitPage

from rfp_engine.ui import launcher

# page scripts, relative to app.py (Streamlit resolves page paths against the entrypoint file)
RUNS_PAGE = "rfp_engine/ui/pages/run_page.py"
NEW_RUN_PAGE = "rfp_engine/ui/pages/new_run_page.py"
ARCHITECTURE_PAGE = "rfp_engine/ui/pages/architecture_page.py"
GLOSSARY_PAGE = "rfp_engine/ui/pages/glossary_page.py"
SELECTED_RUN = "selected_run"  # session-state key of the run shown on the Runs page


def navigation() -> StreamlitPage:
    """The always-visible sidebar navigation. The Runs page is the default (served at the app's root URL)."""
    return st.navigation([
        st.Page(RUNS_PAGE, title="Runs", icon=":material/folder_open:", url_path="runs", default=True),
        st.Page(NEW_RUN_PAGE, title="New run", icon=":material/add:", url_path="new-run"),
        st.Page(ARCHITECTURE_PAGE, title="Architecture", icon=":material/account_tree:", url_path="architecture"),
        st.Page(GLOSSARY_PAGE, title="Glossary", icon=":material/menu_book:", url_path="glossary"),
    ])


def password_gate() -> bool:
    """Return True when the user may proceed. No gate when ``APP_PASSWORD`` is unset."""
    expected = os.environ.get("APP_PASSWORD", "").strip()
    if not expected or st.session_state.get("authed"):
        return True
    st.title("RFP Engine")
    with st.form("login"):
        pw = st.text_input("Password", type="password")
        if st.form_submit_button("Sign in", type="primary"):
            if hmac.compare_digest(pw.encode(), expected.encode()):
                st.session_state["authed"] = True
                st.rerun()
            st.error("Wrong password.")
    return False


def open_run(run_id: str) -> None:
    """Go to the Runs page showing ``run_id`` (and put it in the URL)."""
    st.session_state[SELECTED_RUN] = run_id
    st.switch_page(RUNS_PAGE, query_params={"run": run_id})


def start_and_open(start: Callable[[], str]) -> None:
    """Call a launcher function that starts a run, then open the new run.

    Engine and validation errors are shown in the page instead of crashing it.
    """
    try:
        run_id = start()
    except launcher.EngineUnavailable as e:
        st.error(str(e), icon=":material/power_off:")
    except (ValueError, FileNotFoundError) as e:
        st.error(f"Could not start: {e}")
    except Exception as e:  # noqa: BLE001 - UI boundary: engine start-up failure is shown with its traceback
        st.error("The engine failed to start this run.")
        st.exception(e)
    else:
        open_run(run_id)
