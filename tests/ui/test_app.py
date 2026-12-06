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
