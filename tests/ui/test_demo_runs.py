"""Demo runs: scripts/make_demo_runs.py writes complete, valid runs (base, revision and a live replay) that match the engine."""

from __future__ import annotations

import shutil

import make_demo_runs as mock

from rfp_engine.agent_1_research.stage_01_intake.extract import build_intake_report
from rfp_engine.agent_3_qa.stage_12_checks.checks import CHECKS
from rfp_engine.agent_3_qa.stage_12_checks.index import LEDGER_SECTION, WHAT_CHANGED_SECTION
from rfp_engine.agent_3_qa.stage_14_gate.gate import BLOCKING
from rfp_engine.core import runstore
from rfp_engine.ui import data
from rfp_engine.ui.tabs.tab_8_revise import format_changes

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


# --------------------------------------------------------------------------- the demo matches the engine (legends never contradict it)


def test_checks_use_engine_names_severities_and_per_constraint_d5() -> None:
    engine = {cid: (name, sev) for cid, name, sev, _ in CHECKS}
    for run_id in (mock.BASE_RUN_ID, mock.REVISION_RUN_ID):
        run = data.load_run(run_id)
        constraints = [c.id for c in run.extraction.constraints]
        for rnd in run.qa_rounds:
            checks = run.get(f"12_checks_round_{rnd}")
            ids = [c.check_id for c in checks]
            assert "D5" not in ids and [i for i in ids if i.startswith("D5:")] == [f"D5:{c}" for c in constraints]
            for c in checks:
                if c.check_id.startswith("D5:"):
                    assert c.name.startswith("Constraint ") and c.target_ids[0] == c.check_id[3:]
                elif c.check_id == "D12":
                    assert c.name == engine["D12"][0] and c.severity in ("major", "minor")
                else:
                    assert (c.name, c.severity) == engine[c.check_id], c.check_id


def test_gate_and_objections_follow_engine_rules() -> None:
    for run_id in (mock.BASE_RUN_ID, mock.REVISION_RUN_ID):
        run = data.load_run(run_id)
        first, last = run.gate_history
        assert first.reason.startswith("2 blocking checks failed (D3, D7)") and "min rubric 3.0 < 3.5" in first.reason
        assert first.route_to == sorted(first.route_to)
        assert last.decision == "pass" and last.reason.startswith("All blocking checks passed")
        for o in run.objections:
            assert o.id == f"OBJ-{o.round:02d}-{o.id[-2:]}"
            assert o.status != "carried_to_open_issues"  # only on force_exit
            if o.severity not in BLOCKING:
                assert o.status == "open"  # minor objections are never answered
            if o.raised_by == "deterministic":
                assert o.status == "fixed" and o.check_used.endswith("(deterministic)")
        assert all(s.section != LEDGER_SECTION for s in run.deck_spec.slides)


def test_intake_report_has_engine_keys() -> None:
    run = data.load_run(mock.BASE_RUN_ID)
    report = run.get("01_intake_report")
    assert set(report) == set(build_intake_report(run.extraction, [], requote_attempted=False, magnitude_fixes=[]))
    assert report["quotes_verified"] == report["quotes_total"] > 0


def test_revision_diff_and_what_changed_slide_are_engine_shaped() -> None:
    base, rev = data.load_run(mock.BASE_RUN_ID), data.load_run(mock.REVISION_RUN_ID)
    diff = rev.get("01_revision_diff")
    assert all({"kind", "old_id", "new_id", "name", "changes"} <= set(m) for m in diff["modified"])
    assert format_changes(diff["modified"][0]["changes"]) == "amount: 5,000,000 → 4,000,000"
    statuses = {c["status"] for c in diff["slide_changes"]}
    assert statuses == {"unchanged", "changed", "added", "removed"}
    sections = [s.section for s in rev.deck_spec.slides]
    assert sections.count(WHAT_CHANGED_SECTION) == 1 and WHAT_CHANGED_SECTION not in [s.section for s in base.deck_spec.slides]
    assert sections.index(WHAT_CHANGED_SECTION) == 2  # right after the executive summary
    assert rev.config.evidence_mode == "frozen" and base.config.evidence_mode == "live"
