"""Stage 08 Solution: the solution validator and the code clean-up (renumbering, excluded solutions kept out of scope)."""

from __future__ import annotations

import bundle_factory as bf

from rfp_engine.agent_2_strategy.stage_08_solution.schema import Risk
from rfp_engine.agent_2_strategy.stage_08_solution.solution import _ensure_exclusions, _renumber, ttv_months, validate_solution


def _risks(n: int) -> list[Risk]:
    return [Risk(id=f"R{i}", description="d", likelihood="low", impact="low", mitigation="m", owner="o") for i in range(n)]


def test_valid_plan_passes_and_too_few_risks_are_reported():
    b = bf.build_bundle()
    assert validate_solution(b.solution, b) == ["only 1 risks; give 4-10 material risks"]
    plan = b.solution.model_copy(update={"risks": _risks(4)})
    assert validate_solution(plan, b) == []


def test_quick_win_must_end_inside_the_time_to_value_window():
    b = bf.build_bundle()
    assert ttv_months(b.extraction) == 6
    areas = [a.model_copy(update={"initiatives": [i.model_copy(update={"end_month": 9}) if i.phase == "quick_win" else i
                                                  for i in a.initiatives]}) for a in b.solution.areas]
    plan = b.solution.model_copy(update={"areas": areas, "risks": _risks(4)})
    assert any("quick_win must end by month 6" in e for e in validate_solution(plan, b))


def test_renumber_gives_stable_ids_and_remaps_dependencies():
    b = bf.build_bundle()
    first, *rest = b.solution.areas
    inits = [first.initiatives[0].model_copy(update={"id": "X-9"}),
             first.initiatives[1].model_copy(update={"id": "X-3", "dependencies": ["X-9", "gone"]})]
    plan = _renumber(b.solution.model_copy(update={"areas": [first.model_copy(update={"initiatives": inits}), *rest]}))
    got = plan.areas[0].initiatives
    assert [i.id for i in got] == ["IN-01", "IN-02"] and got[1].dependencies == ["IN-01"]
    assert [r.id for r in plan.risks] == ["RK-01"]


def test_excluded_solution_missing_from_out_of_scope_is_added():
    b = bf.build_bundle()
    assert _ensure_exclusions(b.solution, b.extraction) == b.solution  # already listed
    areas = [a.model_copy(update={"out_of_scope": []}) for a in b.solution.areas]
    plan = _ensure_exclusions(b.solution.model_copy(update={"areas": areas}), b.extraction)
    assert plan.areas[0].out_of_scope == ["ERP replacement - excluded by the client (C-03)"]
