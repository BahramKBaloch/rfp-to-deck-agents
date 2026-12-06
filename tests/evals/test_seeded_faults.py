"""Seeded faults (evals/seeded_faults.py): the clean bundle passes every blocking check; every seeded fault is caught."""

from __future__ import annotations

import copy

import bundle_factory as bf
import pytest

from evals.seeded_faults import FAULTS, FaultNotApplicable, run_fault_suite
from rfp_engine.agent_3_qa.stage_12_checks.checks import run_checks

BLOCKING = ("blocker", "major")

# The check that is *designed* to catch each fault (others may catch it too, e.g. D4 on stale slides).
EXPECTED = {
    "cost_over_cap": "D5:C-01",
    "fabricated_evidence_id": "D1",
    "double_counted_lever": "D6",
    "excluded_solution_initiative": "D5:C-03",
    "unbound_number_on_slide": "D3",
    "uncovered_requirement": "D8",
    "working_capital_in_pnl": "D6",
    "missing_assumption_flag": "D7",
    "overpromise_language": "D12",
    "vendor_only_benchmark": "D11",
}


@pytest.fixture(scope="module", params=["USD", "GBP"])
def clean(request):
    return bf.build_bundle(request.param)


def test_every_fault_has_an_expected_catcher():
    assert set(FAULTS) == set(EXPECTED)


def test_clean_bundle_passes_all_blocker_and_major_checks(clean):
    failing = [(c.check_id, c.detail) for c in run_checks(clean) if not c.passed and c.severity in BLOCKING]
    assert failing == []


def test_every_fault_is_caught_by_a_blocking_check(clean):
    report = run_fault_suite(clean)
    assert [r["fault"] for r in report] == list(FAULTS)
    for r in report:
        assert r["applicable"], r
        assert r["caught"], r
        assert EXPECTED[r["fault"]] in r["by_checks"], r


@pytest.mark.parametrize("name", list(FAULTS))
def test_faults_do_not_mutate_the_input(clean, name):
    before = copy.deepcopy(clean)
    FAULTS[name](clean)
    assert clean.deck == before.deck and clean.value_model == before.value_model and clean.claims == before.claims
    assert clean.extraction == before.extraction and clean.solution == before.solution and clean.evidence == before.evidence


def test_inapplicable_fault_is_reported_not_crashed(clean):
    b = copy.deepcopy(clean)
    b.extraction.constraints = [c for c in b.extraction.constraints if c.kind != "budget_cap"]
    with pytest.raises(FaultNotApplicable):
        FAULTS["cost_over_cap"](b)
    report = {r["fault"]: r for r in run_fault_suite(b)}
    assert report["cost_over_cap"] == {"fault": "cost_over_cap", "applicable": False, "caught": False, "by_checks": [],
                                       "note": "no numeric budget cap"}


def test_pre_existing_failures_do_not_count_as_catches(clean):
    b = copy.deepcopy(clean)
    b.deck.slides[6].right.bullets[0].text += " plus $55.5M upside"  # D3 already fails before any fault
    report = {r["fault"]: r for r in run_fault_suite(b)}
    assert report["unbound_number_on_slide"]["caught"]  # new finding changes D3's detail
    assert "D3" not in report["overpromise_language"]["by_checks"]


@pytest.mark.parametrize("solution, text", [("outsourcing of the service desk", "No outsourcing of the service desk"),
                                            ("site closures", "There will be no site closures")])
def test_excluded_solution_fault_for_action_style_exclusions(clean, solution: str, text: str):
    b = copy.deepcopy(clean)
    c = next(c for c in b.extraction.constraints if c.kind == "excluded_solution")
    c.solution, c.text = solution, text
    report = {r["fault"]: r for r in run_fault_suite(b)}
    assert f"D5:{c.id}" in report["excluded_solution_initiative"]["by_checks"]


def test_cost_over_cap_fault_breaks_a_short_period_cap(clean):
    b = copy.deepcopy(clean)
    cap = next(c for c in b.extraction.constraints if c.kind == "budget_cap")
    cap.period_months, cap.amount = 3, 1_500_000  # 3 months of the clean year-1 cost (2.0M / 12 * 3 = 0.5M) fits
    assert all(c.passed for c in run_checks(b) if c.check_id == f"D5:{cap.id}")
    report = {r["fault"]: r for r in run_fault_suite(b)}
    assert f"D5:{cap.id}" in report["cost_over_cap"]["by_checks"]
