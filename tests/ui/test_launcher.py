"""UI launcher: starting runs from the UI, including when the engine is not installed."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from rfp_engine.ui import launcher

# --------------------------------------------------------------------------- launcher


def test_launcher_engine_unavailable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setitem(sys.modules, "rfp_engine.runner", None)
    rfp = tmp_path / "rfp.md"
    rfp.write_text("x")
    with pytest.raises(launcher.EngineUnavailable, match="Engine not available"):
        launcher.start_new_run(rfp, "t", {})
    with pytest.raises(launcher.EngineUnavailable):
        launcher.start_revision("mock-demo", "change budget")


def test_launcher_calls_runner(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[tuple] = []
    fake = type(sys)("rfp_engine.runner")
    fake.start_run = lambda cfg: calls.append(("run", cfg)) or "new-run"
    fake.start_revision = lambda parent, cr, options=None: calls.append(("rev", parent, cr, options)) or "new-rev"
    monkeypatch.setitem(sys.modules, "rfp_engine.runner", fake)
    rfp = tmp_path / "rfp.md"
    rfp.write_text("x")
    assert launcher.start_new_run(rfp, "label", {"profile": "dev", "max_qa_rounds": 2, "evidence_mode": "frozen"}) == "new-run"
    cfg = calls[0][1]
    assert cfg.max_qa_rounds == 2 and cfg.evidence_mode == "frozen" and cfg.run_label == "label"
    assert cfg.models and all("haiku" in m or "luna" in m for m in cfg.models.values())
    assert launcher.start_revision("p", "do x") == "new-rev"
    assert calls[-1] == ("rev", "p", "do x", None)  # no options: the engine takes everything from the parent
    assert launcher.start_revision("p", "do y", {"max_qa_rounds": 5, "max_cost_usd": 20}) == "new-rev"
    assert calls[-1] == ("rev", "p", "do y", {"max_qa_rounds": 5, "max_cost_usd": 20.0})
    with pytest.raises(ValueError):
        launcher.start_revision("p", "do z", {"max_qa_rounds": 7})


def test_launcher_validates_options(tmp_path: Path) -> None:
    for bad in (0, launcher.MAX_QA_ROUNDS_UI + 1):
        with pytest.raises(ValueError, match="max_qa_rounds"):
            launcher.build_run_config(tmp_path / "a.md", "x", {"max_qa_rounds": bad})
    with pytest.raises(ValueError, match="budget"):
        launcher.build_run_config(tmp_path / "a.md", "x", {"max_cost_usd": 0.5})
    with pytest.raises(ValueError):
        launcher.build_run_config(tmp_path / "a.md", "x", {"evidence_mode": "nope"})
    with pytest.raises(ValueError):
        launcher.save_upload("evil.exe", b"x")
    assert launcher.build_run_config(tmp_path / "a.md", "x", {}).models == {}


# --------------------------------------------------------------------------- review regressions


def test_engine_stub_holds_even_after_real_import(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A disabled engine must stay disabled when ``rfp_engine.runner`` was imported earlier in the process."""
    import rfp_engine

    monkeypatch.setattr(rfp_engine, "runner", object(), raising=False)  # as if imported by another test
    monkeypatch.setitem(sys.modules, "rfp_engine.runner", None)
    rfp = tmp_path / "rfp.md"
    rfp.write_text("x")
    with pytest.raises(launcher.EngineUnavailable):
        launcher.start_new_run(rfp, "t", {})


# --------------------------------------------------------------------------- run options: rounds, budget, models


def test_rounds_bounds_and_defaults(tmp_path: Path) -> None:
    assert launcher.MAX_QA_ROUNDS_UI == 6
    for rounds in range(1, 7):
        assert launcher.build_run_config(tmp_path / "a.md", "x", {"max_qa_rounds": rounds}).max_qa_rounds == rounds
    cfg = launcher.build_run_config(tmp_path / "a.md", "x", {})
    assert cfg.max_qa_rounds == launcher.default_limits()["max_qa_rounds"] == 3
    assert cfg.max_cost_usd == launcher.default_limits()["max_cost_usd"] == 15.0


def test_budget_override_lands_in_run_config(tmp_path: Path) -> None:
    assert launcher.build_run_config(tmp_path / "a.md", "x", {"max_cost_usd": 22}).max_cost_usd == 22.0


@pytest.mark.parametrize("profile", launcher.PROFILES)
def test_unchanged_model_picks_keep_todays_models(profile: str, tmp_path: Path) -> None:
    """Picking every role's default must not change RunConfig.models (so the LLM cache keeps hitting)."""
    today = launcher.build_run_config(tmp_path / "a.md", "x", {"profile": profile}).models
    assert today == launcher.profile_models(profile)
    picks = dict(launcher.resolved_models(profile))
    assert launcher.build_run_config(tmp_path / "a.md", "x", {"profile": profile, "models": picks}).models == today
    assert launcher.build_run_config(tmp_path / "a.md", "x", {"profile": profile, "models": {}}).models == today


@pytest.mark.parametrize("profile", launcher.PROFILES)
def test_model_overrides_merge_on_the_profile(profile: str, tmp_path: Path) -> None:
    base = launcher.resolved_models(profile)
    cfg = launcher.build_run_config(tmp_path / "a.md", "x", {"profile": profile, "models": {"slides": "google/gemini-3-pro"}})
    assert cfg.models == {**base, "slides": "google/gemini-3-pro"}


@pytest.mark.parametrize("profile", launcher.PROFILES)
def test_resolved_models_match_the_engine(profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The UI's profile merge is the engine's ``runner.resolve_models`` (the UI reads config.yaml itself)."""
    from rfp_engine import runner

    monkeypatch.delenv("RFP_PROFILE", raising=False)
    assert launcher.resolved_models(profile) == runner.resolve_models(profile)
    assert launcher.run_models(profile, {"judge": "openai/gpt-6-luna"}) == runner.resolve_models(profile, {"judge": "openai/gpt-6-luna"})


def test_default_models_follow_rfp_profile_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """With RFP_PROFILE set, the engine runs ``default`` on that profile, so the pickers and one-role overrides must too."""
    from rfp_engine.core.llm.client import load_config

    monkeypatch.setenv("RFP_PROFILE", "dev")
    assert launcher.env_profile() == "dev"
    assert launcher.resolved_models("default") == load_config()["models"] == launcher.resolved_models("dev")
    assert launcher.run_models("default", {}) == {}
    assert launcher.run_models("default", {"slides": "google/gemini-3-pro"}) == {**load_config()["models"], "slides": "google/gemini-3-pro"}
    monkeypatch.setenv("RFP_PROFILE", "nope")
    assert launcher.env_profile() is None


def test_model_ids_are_validated(tmp_path: Path) -> None:
    for bad in ("", "   ", "no-slash", "openai/gpt 6"):
        assert launcher.model_id_error(bad)
        with pytest.raises(ValueError):
            launcher.build_run_config(tmp_path / "a.md", "x", {"models": {"slides": bad}})
    assert launcher.model_id_error("openai/gpt-6-luna") is None
    with pytest.raises(ValueError, match="unknown model role"):
        launcher.build_run_config(tmp_path / "a.md", "x", {"models": {"nope": "openai/gpt-6-luna"}})


def test_role_map_covers_config_and_engine_call_sites() -> None:
    """Every config.yaml role has an agent; each role's agent owns the stages that call it."""
    import re

    from rfp_engine.core.runstore import ROOT
    from rfp_engine.registry import AGENTS, STAGES

    assert set(launcher.ROLE_AGENTS) == set(launcher.resolved_models("default"))
    assert {agent for agent, _ in launcher.ROLE_AGENTS.values()} <= set(AGENTS)
    stage_agent = {s.id: s.agent for s in STAGES}
    call = re.compile(r'(?:llm\.(?:structured|raw)\(|structured_checked\(\s*ctx,\s*"\w+",)\s*f?"(\w+)')
    seen: set[str] = set()
    for py in (ROOT / "rfp_engine").glob("agent_*/stage_*/*.py"):
        stage = next(sid for sid in stage_agent if py.parent.name == f"stage_{sid}")
        for role in call.findall(py.read_text()):
            role = "critic_partner" if role == "critic_" else role  # critics.py builds f"critic_{persona}"
            seen.add(role)
            assert launcher.ROLE_AGENTS[role][0] == stage_agent[stage], (role, py)
    assert {r for r in launcher.ROLE_AGENTS if not r.startswith("critic_")} <= seen


def test_critic_family_warning() -> None:
    assert launcher.same_family_critics(launcher.resolved_models("default")) == []
    assert launcher.same_family_critics(launcher.resolved_models("dev")) == []
    same = {**launcher.resolved_models("default"), "critic_ceo": "anthropic/claude-opus-5.5"}
    assert launcher.same_family_critics(same) == ["critic_ceo"]


def test_model_choices_cover_every_configured_model() -> None:
    choices = launcher.model_choices()
    for profile in launcher.PROFILES:
        assert set(launcher.resolved_models(profile).values()) <= set(choices)
