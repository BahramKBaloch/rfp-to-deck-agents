"""Demo runs: scripts/make_demo_runs.py writes complete, valid runs (base, revision and a live replay)."""

from __future__ import annotations

import shutil

import make_demo_runs as mock

from rfp_engine.core import runstore
from rfp_engine.ui import data

# --------------------------------------------------------------------------- mock run


def test_mock_run_is_complete_and_valid() -> None:
    run = data.load_run(mock.BASE_RUN_ID)
    assert run.errors == {}
    assert set(data.ARTIFACT_TYPES) - set(run.artifacts) == {"01_revision_diff"}
    assert run.qa_rounds == [1, 2]
    assert len(run.events) >= 80
    assert data.gate_outcome(run) == "pass"
    assert [g.decision for g in run.gate_history] == ["revise", "pass"]
    assert {o.status for o in run.objections} >= {"fixed", "rebutted"}
    assert all(s.status == "done" for s in data.stage_timeline(run))
    assert len(run.thumbnails) == len(run.deck_spec.slides)
    assert run.deck_file("pptx") and run.deck_file("pdf")
    assert abs(data.run_cost(run) - sum(c.cost_usd for c in run.llm_calls)) < 1e-6
    rfp = (run.dir / "rfp.txt").read_text()
    assert all(r.source_quote in rfp for r in run.extraction.requirements)


def test_mock_revision_has_diff_and_cached_stages() -> None:
    run = data.load_run(mock.REVISION_RUN_ID)
    assert run.errors == {}
    diff = run.get("01_revision_diff")
    assert diff["added"] and diff["modified"] and diff["slide_changes"]
    assert {s.name for s in data.stage_timeline(run) if s.status == "cached"} == set(diff["reused_stages"])


def test_replay_writes_a_complete_run() -> None:
    run_id = mock.replay(mock.BASE_RUN_ID, delay=0)
    try:
        run = data.load_run(run_id)
        src = data.load_run(mock.BASE_RUN_ID)
        assert run.status == "completed"
        assert len(run.events) == len(src.events)
        assert set(run.artifacts) == set(src.artifacts)
    finally:
        shutil.rmtree(runstore.RUNS_DIR / run_id)
