"""Stage 14 Gate: turning failed checks and critiques into routed objections, and the pass / revise / force_exit decision."""

from __future__ import annotations

import pytest

from rfp_engine.agent_3_qa.stage_12_checks.schema import CheckResult
from rfp_engine.agent_3_qa.stage_13_critique.schema import Critique, ObjectionDraft, RubricScore
from rfp_engine.agent_3_qa.stage_14_gate.gate import decide
from rfp_engine.agent_3_qa.stage_14_gate.objections import objections_from_checks, objections_from_critique

# --------------------------------------------------------------------------- objections


def _failed(check_id: str, severity: str, targets: list[str], detail: str) -> CheckResult:
    return CheckResult(check_id=check_id, name=f"name {check_id}", passed=False, severity=severity, target_ids=targets, detail=detail)


def test_objections_from_checks_route_per_target():
    checks = [
        _failed("D1", "blocker", ["CL-001", "SL-02"], "CL-001: -> 'EV-9' missing; SL-02: number cites bad source"),
        _failed("D5:C-01", "blocker", ["C-01", "COST-01"], "Costs exceed the cap"),
        _failed("D12", "minor", ["SL-03"], "SL-03: 'certainly' in action_title"),
        CheckResult(check_id="D3", name="n", passed=True, severity="major", target_ids=[], detail="ok"),
    ]
    objs = objections_from_checks(checks, 2)
    assert [o.id for o in objs] == ["OBJ-02-01", "OBJ-02-02", "OBJ-02-03", "OBJ-02-04"]  # budget breach = one objection
    by_target = {(o.check_used.split()[0], o.target_id): o for o in objs}
    assert by_target[("D1", "CL-001")].owner == "research" and "EV-9" in by_target[("D1", "CL-001")].finding
    assert by_target[("D1", "SL-02")].owner == "strategy" and "bad source" in by_target[("D1", "SL-02")].finding
    assert by_target[("D5:C-01", "C-01")].owner == "value" and by_target[("D5:C-01", "C-01")].category == "constraint"
    assert by_target[("D12", "SL-03")].severity == "minor" and by_target[("D12", "SL-03")].owner == "strategy"
    assert all(o.raised_by == "deterministic" and o.status == "open" for o in objs)


def test_objections_route_by_target_kind():
    objs = objections_from_checks([_failed("D5:C-03", "blocker", ["C-03", "IN-07", "SL-04"], "x"),
                                   _failed("D9", "major", ["LV-02", "IN-01"], "y")], 1)
    assert [(o.target_id, o.owner) for o in objs] == [("IN-07", "strategy"), ("SL-04", "strategy"),
                                                      ("LV-02", "value"), ("IN-01", "strategy")]


def test_constraint_objection_collapses_when_all_targets_share_its_owner():
    objs = objections_from_checks([_failed("D5:C-02", "major", ["C-02", "LV-01", "LV-02", "LV-03"], "nothing in window"),
                                   _failed("D5:C-04", "major", ["C-04", "LV-01", "IN-02"], "LV-01: x; IN-02: y")], 1)
    assert [(o.target_id, o.owner) for o in objs] == [("C-02", "value"), ("LV-01", "value"), ("IN-02", "strategy")]


def test_objections_overflow_targets_are_folded():
    objs = objections_from_checks([_failed("D8", "major", [f"R-{i:02d}" for i in range(8)], "x")], 1)
    assert len(objs) == 6 and objs[-1].target_id == "R-05,R-06,R-07"


def _critique(scores: list[int], objections: list[ObjectionDraft] | None = None) -> Critique:
    criteria = ["evidence_strength", "logic_and_structure", "realism_and_honesty", "constraint_fit", "executive_clarity", "actionability"]
    return Critique(persona_summary="", rubric=[RubricScore(criterion=c, rationale="", score=s) for c, s in zip(criteria, scores)],
                    objections=objections or [], would_sign=True)


def test_objections_from_critique():
    drafts = [ObjectionDraft(target_id="LV-01", category="double_count", severity="major", finding="f", check_used="c", required_fix="r"),
              ObjectionDraft(target_id="SL-02", category="clarity", severity="minor", finding="f", check_used="c", required_fix="r")]
    objs = objections_from_critique(_critique([4] * 6, drafts), "ceo", 1, 3)
    assert [o.id for o in objs] == ["OBJ-01-04", "OBJ-01-05"]
    assert [o.owner for o in objs] == ["value", "strategy"] and all(o.raised_by == "ceo" for o in objs)
    with pytest.raises(ValueError):
        objections_from_critique(_critique([4] * 6), "intern", 1, 0)


# --------------------------------------------------------------------------- gate


def _ok(cid: str = "D1", severity: str = "blocker") -> CheckResult:
    return CheckResult(check_id=cid, name="n", passed=True, severity=severity, target_ids=[], detail="ok")


def test_gate_pass():
    g = decide(1, [_ok(), _failed("D12", "minor", ["SL-01"], "x")], _critique([4] * 6), _critique([5] * 6), [], 3)
    assert g.decision == "pass" and g.route_to == [] and g.rubric_min == 4.0


def test_gate_revise_routes_to_owners_of_open_blocking_objections():
    checks = [_failed("D6", "blocker", ["LV-01"], "dup")]
    objs = objections_from_checks(checks, 1)
    objs += objections_from_critique(_critique([4] * 6, [ObjectionDraft(target_id="EV-1", category="evidence", severity="major",
                                                                        finding="f", check_used="c", required_fix="r")]), "partner", 1, len(objs))
    g = decide(1, checks, _critique([4] * 6), _critique([4] * 6), objs, 3)
    assert g.decision == "revise" and g.route_to == ["research", "value"]
    assert g.open_blockers == 1 and g.open_majors == 1


def test_gate_force_exit_at_cap():
    checks = [_failed("D10", "major", ["deck"], "too many slides")]
    g = decide(3, checks, _critique([4] * 6), _critique([4] * 6), objections_from_checks(checks, 3), 3)
    assert g.decision == "force_exit" and g.route_to == ["strategy"] and "cap 3" in g.reason


def test_gate_low_rubric_revises_even_without_objections():
    g = decide(1, [_ok()], _critique([4, 4, 3, 4, 4, 4]), _critique([5] * 6), [], 3)
    assert g.decision == "revise" and g.route_to == ["strategy"] and g.rubric_min == 3.0


def test_gate_ignores_resolved_objections_and_missing_critics():
    objs = objections_from_checks([_failed("D1", "blocker", ["CL-1"], "x")], 1)
    for o in objs:
        o.status = "fixed"
    g = decide(2, [_ok()], None, None, objs, 3)
    assert g.decision == "pass" and "rubric not assessed" in g.reason
    objs[0].status = "rebuttal_rejected"
    assert decide(2, [_ok()], None, None, objs, 3).decision == "revise"
