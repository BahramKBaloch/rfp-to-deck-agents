"""Streamlit app: every page and tab renders without errors, navigation keeps the selected run, regressions stay fixed."""

from __future__ import annotations

import json
import re
import shutil
import sys
from typing import Any

import make_demo_runs as mock
import pytest
from streamlit.testing.v1 import AppTest

from rfp_engine.core import runstore
from rfp_engine.core.runstore import ROOT
from rfp_engine.core.schemas.run import RunManifest
from rfp_engine.ui import data, shell


def _app(run: str | None = None, page: str | None = None) -> AppTest:
    """Run the app, optionally with ``?run=<run>`` in the URL, then optionally switch to a page script."""
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    if run:
        at.query_params["run"] = run
    at.run()
    if page:
        at.switch_page(page).run()
    return at


def _assert_clean(at: AppTest) -> None:
    assert not at.exception, [e.value for e in at.exception]
    assert not at.error, [e.value for e in at.error]


# --------------------------------------------------------------------------- app


@pytest.mark.parametrize("run_id", ["mock-demo", "mock-demo-revision"])
def test_every_tab_renders(run_id: str) -> None:
    at = _app(run=run_id)
    _assert_clean(at)
    assert [t.label for t in at.tabs][:9] == [
        "Live", "Requirements", "Evidence", "Value", "QA", "Traceability", "Deck", "Revise", "Cost & trace"]
    for tab in at.tabs[:9]:
        assert len(tab.children) > 0, f"tab {tab.label} is empty"
    assert at.title[0].value == "Kestrel Components (fictional)"


@pytest.mark.parametrize("run_id", ["mock-demo", "mock-demo-revision"])
def test_every_tab_has_one_legend(run_id: str) -> None:
    """Each run tab explains its codes in exactly one closed "How to read this tab" box."""
    at = _app(run=run_id)
    _assert_clean(at)
    for tab in at.tabs[:9]:
        legends = [e for e in tab.expander if "How to read this tab" in e.label]
        assert len(legends) == 1, f"tab {tab.label} has {len(legends)} legends"


def test_sidebar_navigation_keeps_the_selected_run() -> None:
    """Runs -> Architecture -> Runs comes back to the same run, even when the URL lost ``?run=``."""
    at = _app(run="mock-demo-revision")
    _assert_clean(at)
    assert at.sidebar.selectbox[0].value == "mock-demo-revision"
    at.query_params.clear()
    at.switch_page(shell.ARCHITECTURE_PAGE).run()
    _assert_clean(at)
    assert at.title[0].value == "Agent architecture"
    at.switch_page(shell.RUNS_PAGE).run()
    _assert_clean(at)
    assert any(c.value == "Run `mock-demo-revision`" for c in at.caption)
    assert at.query_params["run"] == "mock-demo-revision"


def test_picking_a_run_updates_the_url() -> None:
    at = _app(run="mock-demo-revision")
    at.sidebar.selectbox[0].select("mock-demo").run()
    _assert_clean(at)
    assert at.query_params["run"] == "mock-demo"
    assert any(c.value == "Run `mock-demo`" for c in at.caption)


def test_architecture_page_draws_only_the_chosen_view() -> None:
    """One diagram at a time: a Mermaid diagram inside a hidden tab came out blank."""
    at = _app(page=shell.ARCHITECTURE_PAGE)
    _assert_clean(at)
    assert at.segmented_control[0].value == "Overview"
    for view in ("Overview", "Control flow", "Data flow", "Stage contracts"):
        at.segmented_control[0].set_value(view).run()
        _assert_clean(at)
        assert not at.tabs
        iframes = at.get("iframe")
        assert len(iframes) == (0 if view == "Stage contracts" else 1), view


def test_stages_are_shown_as_number_and_title() -> None:
    """Live feed and cost tables show "05 Value model", not the raw stage id "05_value_model"."""
    at = _app(run="mock-demo")
    stage_columns = [df.value["stage"] for df in at.dataframe if "stage" in df.value.columns]
    assert stage_columns and all(re.fullmatch(r"\d\d [A-Z][a-z ]+", s) for col in stage_columns for s in col)
    feed = [m.markdown[0].value for m in at.chat_message]
    assert any("· 14 Gate ·" in text for text in feed)


def test_new_run_page_renders() -> None:
    at = _app(page=shell.NEW_RUN_PAGE)
    _assert_clean(at)
    assert at.title[0].value == "New run"


def test_start_without_engine_shows_message(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "rfp_engine.runner", None)
    at = _app(page=shell.NEW_RUN_PAGE)
    start = next(b for b in at.button if b.label == "Start run")
    start.click().run()
    assert any("Engine not available" in e.value for e in at.error)
    assert not at.exception


def test_password_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_PASSWORD", "s3cret")
    at = _app(run="mock-demo")
    assert not at.tabs
    at.text_input[0].input("wrong")
    at.button[0].click().run()
    assert any("Wrong password" in e.value for e in at.error)
    at.text_input[0].input("s3cret")
    at.button[0].click().run()
    assert len(at.tabs) >= 9


@pytest.mark.parametrize("status", ["running", "failed"])
def test_partial_run_degrades_gracefully(status: str) -> None:
    run_id = f"test-ui-partial-{status}"
    src = runstore.RUNS_DIR / mock.BASE_RUN_ID
    dst = runstore.RUNS_DIR / run_id
    shutil.rmtree(dst, ignore_errors=True)
    (dst / "artifacts").mkdir(parents=True)
    try:
        shutil.copy(src / "artifacts" / "01_extraction.json", dst / "artifacts")
        lines = (src / "events.jsonl").read_text().splitlines()[:20]
        (dst / "events.jsonl").write_text("\n".join(lines) + "\n")
        m = RunManifest.model_validate_json((src / "manifest.json").read_text())
        (dst / "manifest.json").write_text(m.model_copy(update={"run_id": run_id, "status": status, "finished_at": None,
                                                               "stages": [], "gate_decisions": []}).model_dump_json())
        at = _app(run=run_id)
        _assert_clean(at)
        assert len(at.tabs) >= 9
        timeline = data.stage_timeline(data.load_run(run_id))
        assert timeline[-1].status == ("running" if status == "running" else "failed")
    finally:
        shutil.rmtree(dst, ignore_errors=True)


# --------------------------------------------------------------------------- review regressions


_UNESCAPED_DOLLAR = re.compile(r"(?<!\\)\$")


def _markdown_texts(node: Any) -> list[str]:
    """Every markdown-rendered string (bodies, labels, help, progress text) under an AppTest node."""
    out: list[str] = []
    proto = getattr(node, "proto", None)
    for f in ("body", "label", "help", "text"):
        v = getattr(proto, f, None) if proto is not None else None
        if isinstance(v, str):
            out.append(v)
    children = getattr(node, "children", None)
    for child in children.values() if isinstance(children, dict) else []:
        out += _markdown_texts(child)
    return out


def test_dollar_amounts_are_not_rendered_as_latex() -> None:
    """USD runs put several '$' amounts into one markdown string; unescaped, Streamlit renders them as math."""
    run_id = "test-ui-usd"
    src, dst = runstore.RUNS_DIR / mock.BASE_RUN_ID, runstore.RUNS_DIR / run_id
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst)
    try:
        for p in [*dst.glob("artifacts/*.json"), dst / "events.jsonl"]:
            p.write_text(p.read_text().replace("EUR", "USD").replace("€", "$"))
        with (dst / "events.jsonl").open("a") as f:
            f.write(json.dumps({"seq": 10_000, "ts": "2026-12-01T12:00:00+00:00", "type": "agent_message", "agent": "value",
                                "stage": "05_value_model", "message": "run-rate $2.1M/yr, cost $1.2M vs cap $4M", "data": {}}) + "\n")
        at = _app(run=run_id)
        _assert_clean(at)
        texts = _markdown_texts(at.main) + _markdown_texts(at.sidebar)
        assert any("\\$" in t for t in texts)
        offending = [t for t in texts if len(_UNESCAPED_DOLLAR.findall(t)) >= 2]
        assert not offending, offending[:3]
    finally:
        shutil.rmtree(dst, ignore_errors=True)


def test_engine_style_revision_diff_renders() -> None:
    """The engine's diff nests a dict of changed fields per item; the Revise tab must render it."""
    run_id = "test-ui-engine-diff"
    src, dst = runstore.RUNS_DIR / mock.REVISION_RUN_ID, runstore.RUNS_DIR / run_id
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst)
    try:
        diff = {"added": [{"kind": "requirement", "new_id": "R-09", "name": "New workstream"}],
                "removed": [], "modified": [{"kind": "constraint", "old_id": "C-01", "new_id": "C-01", "name": "budget_cap",
                                             "changes": {"amount": [5_000_000.0, 4_000_000.0], "text": ["a", "b"]}}],
                "impacted_stages": ["05_value_model"], "reused_stages": ["04_evidence"],
                "slide_changes": [{"slide": "SL-03", "status": "changed", "old_title": "x", "new_title": "y"}]}
        (dst / "artifacts" / "01_revision_diff.json").write_text(json.dumps(diff))
        _assert_clean(_app(run=run_id))
    finally:
        shutil.rmtree(dst, ignore_errors=True)


def test_chart_scale_follows_magnitude() -> None:
    from rfp_engine.ui.tabs.tab_4_value import scale

    assert scale(2.5e9) == (1e9, "B") and scale(3e6, 1e3) == (1e6, "M") and scale(45_000) == (1e3, "k") and scale(0.0) == (1.0, "")


# --------------------------------------------------------------------------- run options: rounds, budget, models


def _new_run(monkeypatch: pytest.MonkeyPatch) -> tuple[AppTest, list[dict[str, Any]]]:
    """The New run page with ``launcher.start_new_run`` replaced by a recorder that opens ``mock-demo``."""
    from rfp_engine.ui import launcher

    started: list[dict[str, Any]] = []
    monkeypatch.setattr(launcher, "start_new_run", lambda path, label, options: started.append(options) or "mock-demo")
    at = _app(page=shell.NEW_RUN_PAGE)
    _assert_clean(at)
    return at, started


def test_new_run_page_has_rounds_budget_and_models(monkeypatch: pytest.MonkeyPatch) -> None:
    from rfp_engine.registry import AGENTS
    from rfp_engine.ui import launcher

    at, _ = _new_run(monkeypatch)
    rounds = next(s for s in at.slider if s.label == "Max QA rounds")
    assert (rounds.min, rounds.max, rounds.value) == (1, 6, 3)
    budget = next(n for n in at.number_input if n.label == "Budget cap (USD)")
    assert (budget.min, budget.value) == (1.0, 15.0)
    models = next(e for e in at.expander if e.label == "Models")
    assert models.proto.expanded is False
    sections = [m.value for m in models.markdown]
    assert all(f"**{name}**" in sections for name in AGENTS.values())
    defaults = launcher.resolved_models("default")
    for role, model in defaults.items():
        assert at.selectbox(key=f"model_default_{role}").value == model
    assert not at.warning


def test_new_run_models_note_rfp_profile_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from rfp_engine.ui import launcher

    monkeypatch.setenv("RFP_PROFILE", "dev")
    at, _ = _new_run(monkeypatch)
    assert any("RFP_PROFILE=dev" in c.value for c in at.caption)
    for role, model in launcher.resolved_models("dev").items():
        assert at.selectbox(key=f"model_default_{role}").value == model


def test_profile_switch_resets_model_pickers(monkeypatch: pytest.MonkeyPatch) -> None:
    from rfp_engine.ui import launcher

    at, _ = _new_run(monkeypatch)
    at.selectbox(key="model_default_slides").select("anthropic/claude-haiku-5.5").run()
    next(r for r in at.radio if r.label == "Model profile").set_value("dev").run()
    _assert_clean(at)
    for role, model in launcher.resolved_models("dev").items():
        assert at.selectbox(key=f"model_dev_{role}").value == model


def test_new_run_sends_only_changed_models(monkeypatch: pytest.MonkeyPatch) -> None:
    at, started = _new_run(monkeypatch)
    next(s for s in at.slider if s.label == "Max QA rounds").set_value(5)
    next(n for n in at.number_input if n.label == "Budget cap (USD)").set_value(25.0)
    at.selectbox(key="model_default_slides").select("anthropic/claude-haiku-5.5").run()
    next(b for b in at.button if b.label == "Start run").click().run()
    assert not at.exception
    assert started == [{"profile": "default", "max_qa_rounds": 5, "max_cost_usd": 25.0, "evidence_mode": "live",
                        "models": {"slides": "anthropic/claude-haiku-5.5"}}]


def test_same_family_critic_warns(monkeypatch: pytest.MonkeyPatch) -> None:
    at, _ = _new_run(monkeypatch)
    at.selectbox(key="model_default_critic_ceo").select("anthropic/claude-opus-5.5").run()
    _assert_clean(at)
    assert any("less independent" in w.value for w in at.warning)


def test_bad_custom_model_blocks_start(monkeypatch: pytest.MonkeyPatch) -> None:
    at, _ = _new_run(monkeypatch)
    at.selectbox(key="model_default_judge").select("Custom…").run()
    at.text_input(key="custom_default_judge").input("not a model").run()
    assert not at.exception
    assert any("Custom model for judge" in e.value for e in at.error)
    assert next(b for b in at.button if b.label == "Start run").disabled
    at.text_input(key="custom_default_judge").input("google/gemini-3-pro").run()
    _assert_clean(at)
    assert not next(b for b in at.button if b.label == "Start run").disabled


def test_revise_options_reach_the_launcher(monkeypatch: pytest.MonkeyPatch) -> None:
    from rfp_engine.ui import launcher

    calls: list[tuple] = []
    monkeypatch.setattr(launcher, "start_revision", lambda parent, cr, options=None: calls.append((parent, cr, options)) or "mock-demo")
    at = _app(run="mock-demo")
    _assert_clean(at)
    rounds = at.slider(key="rev_rounds_mock-demo")
    budget = at.number_input(key="rev_budget_mock-demo")
    cfg = data.load_run("mock-demo").config
    assert (rounds.max, rounds.value, budget.value) == (6, cfg.max_qa_rounds, cfg.max_cost_usd)
    rounds.set_value(6)
    budget.set_value(30.0)
    at.text_area(key="cr_mock-demo").input("Budget is now lower.")
    next(b for b in at.button if b.label == "Start revision").click().run()
    assert not at.exception
    assert calls == [("mock-demo", "Budget is now lower.", {"max_qa_rounds": 6, "max_cost_usd": 30.0})]


def test_untouched_revise_form_inherits_the_parent(monkeypatch: pytest.MonkeyPatch) -> None:
    from rfp_engine.ui import launcher

    calls: list[tuple] = []
    monkeypatch.setattr(launcher, "start_revision", lambda parent, cr, options=None: calls.append((parent, cr, options)) or "mock-demo")
    at = _app(run="mock-demo")
    at.text_area(key="cr_mock-demo").input("Budget is now lower.")
    next(b for b in at.button if b.label == "Start revision").click().run()
    assert not at.exception
    assert calls == [("mock-demo", "Budget is now lower.", {})]


def test_revise_limits_outside_ui_bounds_are_kept() -> None:
    """A CLI parent with 8 rounds / $0.5 shows clamped values; leaving them untouched sends nothing (inherits 8 / $0.5)."""
    from rfp_engine.ui.tabs import tab_8_revise as rev

    parent = {"max_qa_rounds": 8, "max_cost_usd": 0.5}
    shown = rev.shown_limits(parent)
    assert shown == {"max_qa_rounds": 6, "max_cost_usd": 1.0}
    assert rev.changed_limits(dict(shown), shown) == {}
    assert rev.changed_limits({"max_qa_rounds": 4, "max_cost_usd": 1.0}, shown) == {"max_qa_rounds": 4}
