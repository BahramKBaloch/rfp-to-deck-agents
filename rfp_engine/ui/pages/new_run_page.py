"""New run page (Streamlit page script): upload an RFP or pick an example, set options, start a run.

When the run starts, the app switches to the Runs page showing the new run.
"""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from rfp_engine.registry import AGENTS
from rfp_engine.ui import data, glossary, launcher
from rfp_engine.ui.helpers import md
from rfp_engine.ui.shell import start_and_open

LABEL_HELP = "Becomes the end of the run id: YYYYMMDD-HHMMSS-<label>. A revision adds '-rev'."
_ROUND = glossary.meaning("term", "round")
ROUNDS_HELP = (f"A QA round is {_ROUND[:1].lower()}{_ROUND[1:]} The deck passes when no blocker/major check fails, no blocker/major "
               f"objection is open and every critic score is ≥ {glossary.MIN_RUBRIC}. Still failing at this cap = force_exit: "
               "blocker/major objections still open go on an Open issues slide.  \n"
               "Each extra round costs up to about $2.50-3 on the default models (less on dev, or when only slides "
               "or rebuttals are redone). The run stops at the budget cap.")
BUDGET_HELP = ("Hard stop in USD for this run: it stops there and keeps what it has. "
               "A full run on the default models costs about $7-9. Default from config.yaml.")
CUSTOM = "Custom…"
MODELS_NOTE = "Defaults are the current setup - change only if needed."
# stage_04_evidence/pipeline.py _load_pack: frozen mode with no pack id (none is set here) warns and searches live
EVIDENCE_HELP = ("**live** · searches the web for benchmarks.  \n"
                 "**frozen** · replays a stored evidence pack. A new run has no pack yet, so it searches live as well "
                 "(with a warning). Revisions reuse their parent's pack; only questions not in it are searched live.")


def _limits_note() -> str:
    """The fixed limits from config.yaml that every new run gets (not editable here)."""
    cfg = launcher.build_run_config(Path("rfp.md"), "", {})
    return (f"Fixed for every run (config.yaml): up to {cfg.max_research_questions} research questions "
            f"with {cfg.max_sources_per_question} sources each.")


def _model_picker(profile: str, role: str, default: str, choices: list[str]) -> tuple[str, str | None]:
    """One role's model selectbox (+ a text box for a custom id). Returns (model id, error or None)."""
    stages = launcher.ROLE_AGENTS[role][1]
    tip = f"{glossary.meaning('model_role', role)} Used in {stages}. Role `{role}` in config.yaml."
    if role == "responder":
        tip += " Runs in Agent 3's QA loop, but writes as the authors."
    options = [*choices, CUSTOM] if default in choices else [default, *choices, CUSTOM]
    # keys include the profile, so switching the profile resets every picker to that profile's models
    pick = st.selectbox(glossary.name("model_role", role), options, index=options.index(default),
                        key=f"model_{profile}_{role}", help=tip)
    if pick != CUSTOM:
        return pick, None
    custom = st.text_input(f"Custom model for {role}", key=f"custom_{profile}_{role}", placeholder="provider/model-id",
                           help="Any OpenRouter model id, e.g. google/gemini-3-pro. Format: provider/model, no spaces.")
    err = launcher.model_id_error(custom)
    return custom.strip(), (f"Custom model for {role} {err}." if err else None)


def _models_section(profile: str) -> tuple[dict[str, str], list[str]]:
    """The closed "Models" expander: one picker per role, grouped by agent. Returns (role -> model, errors)."""
    defaults = launcher.resolved_models(profile)
    choices = launcher.model_choices()
    picks: dict[str, str] = {}
    errors: list[str] = []
    with st.expander("Models", icon=":material/smart_toy:"):
        st.caption(MODELS_NOTE)
        if profile == "default" and (env := launcher.env_profile()):
            st.caption(f"RFP_PROFILE={env} is set on this server, so default starts from the {env} models.")
        for agent, agent_name in AGENTS.items():
            st.markdown(f"**{agent_name}**")
            for role, (owner, _) in launcher.ROLE_AGENTS.items():
                if owner != agent or role not in defaults:
                    continue
                picks[role], err = _model_picker(profile, role, defaults[role], choices)
                if err:
                    errors.append(err)
    if not errors and launcher.same_family_critics({**defaults, **picks}):
        st.warning("Critics on the same model family as the authors are less independent.", icon=":material/warning:")
    for err in errors:
        st.error(err)
    return {r: m for r, m in picks.items() if m != defaults.get(r)}, errors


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
        label = st.text_input("Run label", value=default_label, max_chars=60, help=LABEL_HELP)
    with right:
        st.subheader("Options")
        profile = st.radio("Model profile", launcher.PROFILES, horizontal=True, help=glossary.help_text("model_profile", launcher.PROFILES))
        limits = launcher.default_limits()
        rounds = st.slider("Max QA rounds", 1, launcher.MAX_QA_ROUNDS_UI,
                           min(max(limits["max_qa_rounds"], 1), launcher.MAX_QA_ROUNDS_UI), help=md(ROUNDS_HELP))
        budget = st.number_input("Budget cap (USD)", min_value=launcher.MIN_BUDGET_USD,
                                 value=max(limits["max_cost_usd"], launcher.MIN_BUDGET_USD), step=1.0, help=md(BUDGET_HELP))
        mode = st.radio("Evidence mode", launcher.EVIDENCE_MODES, horizontal=True, help=EVIDENCE_HELP)
        overrides, model_errors = _models_section(profile)
        st.caption(md(_limits_note()))
    ready = ((upload is not None) or (rfp_path is not None)) and not model_errors
    if st.button("Start run", type="primary", icon=":material/play_arrow:", disabled=not ready):
        options = {"profile": profile, "max_qa_rounds": rounds, "max_cost_usd": budget, "evidence_mode": mode,
                   "models": overrides}
        start_and_open(lambda: launcher.start_new_run(
            launcher.save_upload(upload.name, upload.getvalue()) if upload is not None else rfp_path, label, options))


main()
