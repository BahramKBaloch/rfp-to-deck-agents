"""UI data loaders: runs load safely when files are missing, invalid or half-written, and derived views are correct."""

from __future__ import annotations

import dataclasses
import json
import shutil
import time
from pathlib import Path

import make_demo_runs as mock
import pytest

from rfp_engine.agent_3_qa.stage_12_checks.schema import CheckResult
from rfp_engine.core import runstore
from rfp_engine.core.schemas.run import RunConfig
from rfp_engine.ui import data

# --------------------------------------------------------------------------- loaders on missing / broken files


def test_loaders_with_missing_and_invalid_artifacts(tmp_path: Path) -> None:
    run_dir = tmp_path / "r1"
    (run_dir / "artifacts").mkdir(parents=True)
    src = runstore.RUNS_DIR / mock.BASE_RUN_ID
    shutil.copy(src / "artifacts" / "01_extraction.json", run_dir / "artifacts")
    (run_dir / "artifacts" / "05_business_case.json").write_text(json.dumps({"currency": "EUR"}))  # invalid
    (run_dir / "artifacts" / "unrelated_scratch.json").write_text("{}")  # unknown names are ignored
    lines = (src / "events.jsonl").read_text().splitlines()
    (run_dir / "events.jsonl").write_text("\n".join(lines[:5]) + "\n" + lines[5][:20])  # writer mid-append: partial last line
    run = data.load_run("r1", runs_dir=tmp_path)
    assert run.manifest is None and run.config is None and run.status == "starting"  # just written
    assert dataclasses.replace(run, last_activity=0.0).status == "incomplete"  # abandoned: no endless polling
    assert run.extraction is not None
    assert run.business_case is None and "05_business_case" in run.errors
    assert "events" not in run.errors  # partially written last line is not an error
    assert len(run.events) == 5
    assert run.sources == [] and run.evidence == [] and run.objections == [] and run.qa_rounds == []
    assert data.gate_outcome(run) is None
    assert data.constraint_check_status(run) == {}
    assert data.trace_links(run, "R-01").claims == []
    assert data.cost_table(run.llm_calls).empty
    assert run.thumbnails == [] and run.deck_file("pdf") is None
    assert data.client_name(run) == run.extraction.client.name


def test_loader_on_missing_run_dir(tmp_path: Path) -> None:
    run = data.load_run("does-not-exist", runs_dir=tmp_path)
    assert not run.exists and run.artifacts == {} and run.events == [] and run.errors == {}
    assert data.stage_timeline(run) == [] and data.elapsed_seconds(run) is None


def test_constraint_status_from_latest_checks() -> None:
    run = data.load_run(mock.BASE_RUN_ID)
    status = data.constraint_check_status(run)
    assert status and set(status.values()) == {"pass"}


def test_trace_links_resolve_chain() -> None:
    run = data.load_run(mock.BASE_RUN_ID)
    row = next(r for r in run.traceability.rows if r.claim_ids)
    links = data.trace_links(run, row.requirement_id)
    assert links.claims and links.slides and not links.missing_ids


def test_cost_table_groups_sub_stages() -> None:
    run = data.load_run(mock.BASE_RUN_ID)
    table = data.cost_table(run.llm_calls)
    assert not any(":" in s for s in table["stage"])
    assert abs(table["cost_usd"].sum() - data.run_cost(run)) < 1e-6


def test_langfuse_url(monkeypatch: pytest.MonkeyPatch) -> None:
    m = data.load_run(mock.BASE_RUN_ID).manifest.model_copy(update={"langfuse_trace_id": "abc123"})
    monkeypatch.delenv("LANGFUSE_HOST", raising=False)
    monkeypatch.setenv("LANGFUSE_BASE_URL", "https://lf.example/")
    assert data.langfuse_url(m) == "https://lf.example/trace/abc123"
    monkeypatch.delenv("LANGFUSE_BASE_URL")
    assert data.langfuse_url(m) is None


@pytest.mark.parametrize("slug", sorted(data.list_examples()))
def test_revision_hint_strips_evaluator_notes(slug: str) -> None:
    rfp = data.list_examples()[slug]
    base = data.load_run(mock.BASE_RUN_ID)
    run = data.RunData(run_id="x", dir=base.dir, manifest=None, config=RunConfig(rfp_path=str(rfp)), events=[], llm_calls=[], artifacts={})
    hint = data.revision_hint(run)
    assert hint and "expected impact" not in hint.lower() and "not sent to client" not in hint.lower()


def test_revision_hint_empty_for_non_example() -> None:
    assert data.revision_hint(data.load_run(mock.BASE_RUN_ID)) == ""


# --------------------------------------------------------------------------- review regressions


def test_constraint_status_prefers_dedicated_check() -> None:
    base = data.load_run(mock.BASE_RUN_ID)
    cid = base.extraction.constraints[0].id
    checks = [CheckResult(check_id="D3", name="numbers", passed=False, severity="major", target_ids=[cid], detail=""),
              CheckResult(check_id=f"D5:{cid}", name="compiled", passed=True, severity="blocker", target_ids=[cid], detail="")]
    run = dataclasses.replace(base, artifacts={**base.artifacts, "12_checks_round_9": checks})
    assert data.constraint_check_status(run)[cid] == "pass"


def test_running_run_without_activity_is_stalled() -> None:
    """A manifest stuck on 'running' (worker died) must stop the 2 s polling and say so."""
    base = data.load_run(mock.BASE_RUN_ID)
    running = dataclasses.replace(base, manifest=base.manifest.model_copy(update={"status": "running", "finished_at": None}))
    assert dataclasses.replace(running, last_activity=time.time()).is_running
    stalled = dataclasses.replace(running, last_activity=time.time() - data.STALLED_AFTER_S - 1)
    assert stalled.status == "stalled" and not stalled.is_running
