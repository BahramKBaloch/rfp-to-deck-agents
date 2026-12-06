"""New run page (Streamlit page script): upload an RFP or pick an example, set options, start a run.

When the run starts, the app switches to the Runs page showing the new run.
"""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from rfp_engine.ui import data, launcher
from rfp_engine.ui.helpers import md
from rfp_engine.ui.shell import start_and_open


def main() -> None:
    """Draw the New run page."""
    st.title("New run")
    examples = data.list_examples()
    left, right = st.columns([3, 2], gap="large")
    with left:
        source = st.segmented_control("RFP source", ["Upload", "Example"], default="Upload" if not examples else "Example", required=True)
        rfp_path: Path | None = None
        upload = None
        if source == "Upload":
            upload = st.file_uploader("RFP file", type=[s.lstrip(".") for s in launcher.UPLOAD_SUFFIXES])
            default_label = Path(upload.name).stem if upload else ""
        else:
            slug = st.selectbox("Example RFP", list(examples), format_func=lambda s: s.replace("_", " ").title()) if examples else None
            rfp_path = examples.get(slug) if slug else None
            default_label = slug or ""
            if rfp_path:
                with st.expander("Preview RFP"):
                    st.markdown(md(rfp_path.read_text()[:6000]))
        label = st.text_input("Run label", value=default_label, max_chars=60)
    with right:
        st.subheader("Options")
        profile = st.radio("Model profile", launcher.PROFILES, horizontal=True,
                           help="'dev' runs every role on low-cost models (for testing).")
        rounds = st.slider("Max QA rounds", 1, 3, 3)
        mode = st.radio("Evidence mode", launcher.EVIDENCE_MODES, horizontal=True,
                        help="'frozen' reuses a stored evidence pack instead of searching the web.")
    ready = (upload is not None) or (rfp_path is not None)
    if st.button("Start run", type="primary", icon=":material/play_arrow:", disabled=not ready):
        options = {"profile": profile, "max_qa_rounds": rounds, "evidence_mode": mode}
        start_and_open(lambda: launcher.start_new_run(
            launcher.save_upload(upload.name, upload.getvalue()) if upload is not None else rfp_path, label, options))


main()
