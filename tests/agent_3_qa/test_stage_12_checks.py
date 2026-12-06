"""Stage 12 Checks: the deterministic QA checks D1-D12 on a valid test bundle, and the D5 constraint rules
(constraint_rules.py), including the excluded-solution language."""

from __future__ import annotations

import bundle_factory as bf
import pytest
from answer_keys import EXAMPLES, answer_keys
from bundle_factory import slide

from rfp_engine.agent_1_research.stage_05_value_model.engine import compute_business_case
from rfp_engine.agent_2_strategy.stage_10_slides.schema import Bullet, Callout
from rfp_engine.agent_3_qa.stage_12_checks import checks as qa_checks
from rfp_engine.agent_3_qa.stage_12_checks import d02_quotes
from rfp_engine.agent_3_qa.stage_12_checks.checks import run_checks
from rfp_engine.agent_3_qa.stage_12_checks.constraint_rules import check_constraints, excluded_solution_mentions
from rfp_engine.agent_3_qa.stage_12_checks.d02_quotes import quote_match
from rfp_engine.agent_3_qa.stage_12_checks.index import WHAT_CHANGED_SECTION, WHAT_CHANGED_TITLE, number_matches
from rfp_engine.agent_3_qa.stage_12_checks.schema import CheckResult
from rfp_engine.core.context import ArtifactBundle
from rfp_engine.core.schemas.common import NumberRef, Range3


def check(bundle: ArtifactBundle, check_id: str) -> CheckResult:
    results = [c for c in run_checks(bundle) if c.check_id == check_id]
    assert len(results) == 1, f"{check_id} missing"
    return results[0]


def recompute(bundle: ArtifactBundle) -> None:
    bundle.business_case = compute_business_case(bundle.value_model, bundle.extraction)


# --------------------------------------------------------------------------- clean bundle


@pytest.mark.parametrize("currency", ["USD", "GBP"])
def test_clean_bundle_passes_every_check(currency: str):
    results = run_checks(bf.build_bundle(currency))
    failed = [(c.check_id, c.detail) for c in results if not c.passed]
    assert failed == []
    ids = {c.check_id for c in results}
    assert {f"D{i}" for i in (1, 2, 3, 4, 6, 7, 8, 9, 10, 11, 12)} <= ids
    assert {f"D5:C-0{i}" for i in range(1, 7)} <= ids


def test_crashing_check_is_reported_as_failure(b, monkeypatch):
    def boom(idx):
        raise RuntimeError("kaput")

    monkeypatch.setattr(qa_checks, "CHECKS", [("D1", "ID resolution", "blocker", boom)])
    [res, *_] = run_checks(b)
    assert res.check_id == "D1" and not res.passed and "kaput" in res.detail


# --------------------------------------------------------------------------- D1


def test_d1_unknown_evidence_on_claim(b):
    b.claims[0].evidence_ids.append("EV-404")
    r = check(b, "D1")
    assert not r.passed and r.severity == "blocker" and "CL-001" in r.target_ids and "EV-404" in r.detail


def test_d1_numberref_and_calc_sources(b):
    s = slide(b, "SL-02")
    s.left.bullets[0].numbers.append(NumberRef(value=1, unit="pct", display="1%", source="EV-777"))
    s.left.bullets[0].numbers.append(NumberRef(value=1, unit="pct", display="1%", source="CALC:business_case.not_a_field"))
    r = check(b, "D1")
    assert not r.passed and "EV-777" in r.detail and "not_a_field" in r.detail


def test_d1_chart_prefix_source_resolves_but_garbage_does_not(b):
    chart = slide(b, "SL-03").left.chart
    chart.data_source = "CALC:waterfall"
    assert check(b, "D1").passed
    chart.data_source = "CALC:nothing.here"
    assert not check(b, "D1").passed


def test_d1_client_ids_are_valid_claim_grounding(b):
    b.claims[1].evidence_ids = ["K-01"]
    assert check(b, "D1").passed and check(b, "D7").passed


def test_d1_lever_in_unknown_pool(b):
    b.value_model.levers[0].pool_id = "POOL-GHOST"
    r = check(b, "D1")
    assert not r.passed and "LV-01" in r.target_ids


# --------------------------------------------------------------------------- D2


def test_quote_match_exact_fuzzy_and_miss():
    text = "Total investment must not exceed $5M over three years."
    assert quote_match("total  investment must NOT exceed $5M", text) == "exact"
    assert quote_match("Total investment must not excede $5M over three years", text) == "fuzzy"
    assert quote_match("Budget is unlimited", text) is None
    assert quote_match("", text) is None
    assert quote_match("exceed $6M", text) is None  # short quotes must match exactly


def test_d2_fabricated_requirement_quote(b):
    b.extraction.requirements[0].source_quote = "The client wants a moon base"
    r = check(b, "D2")
    assert not r.passed and r.target_ids == ["R-01"]


def test_d2_fuzzy_quote_passes_and_is_noted(b):
    b.extraction.requirements[0].source_quote = "Reduce operating cost through automaton and process redesign"
    r = check(b, "D2")
    assert r.passed and "fuzzy pass: R-01" in r.detail


def test_d2_evidence_from_rejected_source_or_bad_client_quote(b):
    b.evidence[0].source_id = "SRC-004"  # rejected in the register
    b.evidence[2].quote = "Something the client never said"
    r = check(b, "D2")
    assert not r.passed and {"EV-001", "EV-003"} <= set(r.target_ids)


def test_d2_quote_verified_against_snapshot(b, tmp_path, monkeypatch):
    monkeypatch.setattr(d02_quotes, "EVIDENCE_DIR", tmp_path)
    (tmp_path / "snapshots").mkdir()
    (tmp_path / "snapshots" / "abc123.txt").write_text("Studies show automation reduced process costs by 8% on average.")
    b.sources[0].snapshot_hash = "abc123"
    assert check(b, "D2").passed
    b.evidence[0].quote = "automation doubled profits"
    r = check(b, "D2")
    assert not r.passed and "EV-001" in r.target_ids


@pytest.mark.parametrize("slug, key", answer_keys())
def test_answer_key_quotes_verify_against_their_rfp(slug: str, key: dict):
    text = (EXAMPLES / slug / "rfp.md").read_text()
    items = [*key.get("kpis", []), *key.get("constraints", []), *key.get("scope_areas", [])]
    missing = [i["id"] for i in items if i.get("source_quote") and quote_match(i["source_quote"], text) is None]
    assert missing == []
    assert quote_match("This sentence is not in any request for proposal at all.", text) is None


# --------------------------------------------------------------------------- D3


def test_number_matches_rounding_percent_and_sign():
    assert number_matches(2.8e6, "$2.8M", 2_820_000)  # display rounding
    assert number_matches(3e6, "$3M", 2_600_000)  # "$3M" is a legitimate rounding of 2.6M
    assert not number_matches(2.8e6, "$2.8M", 2_900_000)
    assert number_matches(25, "25%", 0.25)
    assert number_matches(-50, "-50%", 50)
    assert not number_matches(2.8e6, "$2.8M", 2_820_000, rounding=False)


def test_d3_unbound_number(b):
    slide(b, "SL-07").right.bullets.append(Bullet(text="Saves $41.3M a year", claim_ids=["CL-001"], numbers=[]))
    r = check(b, "D3")
    assert not r.passed and r.severity == "major" and r.target_ids == ["SL-07"] and "$41.3M" in r.detail


def test_d3_client_stated_numbers_are_allowed(b):
    slide(b, "SL-07").right.bullets.append(Bullet(text="Operating cost of $20M a year today, customer satisfaction at 80%", claim_ids=["CL-002"], numbers=[]))
    assert check(b, "D3").passed


def test_d3_catalogue_matches_need_compatible_units(b):
    # 14% equals payback_month_base (14, a count) but a percentage cannot be a month count
    assert b.business_case.payback_month_base == 14
    slide(b, "SL-07").right.bullets.append(Bullet(text="Adoption reaches 14% in year one", claim_ids=["CL-001"], numbers=[]))
    r = check(b, "D3")
    assert not r.passed and "'14%'" in r.detail


def test_d3_number_must_match_its_cited_source(b):
    refs = slide(b, "SL-03").right.bullets[0].numbers
    refs[0] = NumberRef(value=18, unit="pct", display="18%", source="EV-001")  # EV-001 says 8%
    slide(b, "SL-03").right.bullets[0].text = "Automation typically cuts process cost by 18%"
    r = check(b, "D3")
    assert not r.passed and "does not match its cited source EV-001" in r.detail


def test_d3_binds_the_deck_title_printed_on_the_cover(b):
    b.deck.title = "Horizon can build a $987.6M annual run-rate"
    r = check(b, "D3")
    assert not r.passed and "deck.title" in r.detail and "$987.6M" in r.detail


# --------------------------------------------------------------------------- D4


def test_d4_tampered_business_case(b):
    b.business_case.annual_run_rate_total = Range3(low=1, base=9e6, high=9e6)
    r = check(b, "D4")
    assert not r.passed and r.severity == "blocker" and "annual_run_rate_total.base" in r.detail


def test_d4_calc_numberref_must_equal_computed_value(b):
    ref = slide(b, "SL-02").left.bullets[0].numbers[0]
    ref.value, ref.display = ref.value * 1.5, "$4.2M"
    r = check(b, "D4")
    assert not r.passed and "SL-02" in r.target_ids


def test_d4_scaled_numberref_value_is_accepted(b):
    ref = slide(b, "SL-02").left.bullets[0].numbers[0]
    ref.value = ref.value / 1e6  # writer stored $M; display still matches
    assert check(b, "D4").passed


def test_d4_invalid_value_model(b):
    b.value_model.levers[0].pool_id = "POOL-GHOST"
    r = check(b, "D4")
    assert not r.passed and "unknown pool_id" in r.detail


# --------------------------------------------------------------------------- D5


def d5(bundle: ArtifactBundle, cid: str) -> CheckResult:
    return next(c for c in check_constraints(bundle) if c.check_id == f"D5:{cid}")


def test_d5_budget_over_cap(b):
    b.value_model.costs[0].y2 += 2_000_000
    recompute(b)
    r = d5(b, "C-01")
    assert not r.passed and r.severity == "blocker" and "exceed the cap" in r.detail and "COST-01" in r.target_ids


def test_d5_budget_thin_headroom_warns_but_passes(b):
    b.value_model.costs[0].y3 += 800_000  # 4.8M of 5M -> 4% headroom
    r = d5(b, "C-01")
    assert r.passed and r.severity == "minor" and "WARNING" in r.detail


def test_d5_budget_period_and_currency(b):
    cap = b.extraction.constraints[0]
    cap.period_months, cap.amount = 12, 1_900_000  # year-1 costs are 2.0M
    assert not d5(b, "C-01").passed
    cap.amount = 2_500_000
    assert d5(b, "C-01").passed
    cap.currency = "EUR"
    r = d5(b, "C-01")
    assert not r.passed and "not comparable" in r.detail


@pytest.mark.parametrize("cap_currency, ok", [("$", True), ("usd", True), ("US$", True), ("", True), ("GBP", False)])
def test_d5_budget_currency_symbols_are_normalised(b, cap_currency: str, ok: bool):
    b.extraction.constraints[0].currency = cap_currency
    assert d5(b, "C-01").passed is ok


def test_d5_capex_sub_cap_only_counts_tagged_cost_lines(b):
    sub = b.extraction.constraints[0].model_copy(update={"id": "C-09", "text": "Capex may not exceed 1M", "amount": 1_000_000.0})
    b.extraction.constraints.append(sub)
    r = d5(b, "C-09")  # total costs (4M) exceed 1M, but no line is tagged capex -> cannot be code-checked
    assert r.passed and r.severity == "minor" and "LLM-judged" in r.detail
    b.value_model.costs[0].item = "Automation software (capex)"  # 1.7M
    r = d5(b, "C-09")
    assert not r.passed and r.severity == "blocker" and r.target_ids == ["C-09", "COST-01"]
    sub.amount = 2_000_000.0
    assert d5(b, "C-09").passed
    assert d5(b, "C-01").passed  # the total cap is unaffected


def test_d5_ambiguous_budget_is_llm_judged(b):
    b.extraction.constraints[0].amount = None
    r = d5(b, "C-01")
    assert r.passed and r.severity == "minor"


def test_d5_time_to_value_fails_when_nothing_lands_in_window(b):
    for lv in b.value_model.levers:
        lv.start_month = 9
    for a in b.solution.areas:
        for i in a.initiatives:
            i.start_month = 9
    r = d5(b, "C-02")
    assert not r.passed and r.severity == "major"


def test_d5_payback_constraint_checks_payback_month(b):
    ttv = b.extraction.constraints[1]
    ttv.text, ttv.months = "The programme must reach payback within 18 months", 18
    payback = b.business_case.payback_month_base
    assert payback is not None and d5(b, "C-02").passed == (payback <= 18)
    ttv.months = payback - 1
    r = d5(b, "C-02")
    assert not r.passed and "payback" in r.detail
    ttv.months = payback
    assert d5(b, "C-02").passed


def test_d5_excluded_solution_in_initiative(b):
    b.solution.areas[0].initiatives[0].description = "Replace the legacy ERP with a cloud suite in wave 2"
    r = d5(b, "C-03")
    assert not r.passed and r.severity == "blocker" and "IN-01" in r.target_ids and "replace the legacy erp" in r.detail


def test_d5_excluded_solution_on_slide_but_not_in_out_of_scope_column(b):
    s = slide(b, "SL-07")
    s.right.heading = "What we will not do"
    s.right.bullets.append(Bullet(text="ERP replacement", claim_ids=[], numbers=[]))
    assert d5(b, "C-03").passed
    s.right.heading = "Plan"
    assert not d5(b, "C-03").passed


def test_d5_excluded_solution_ignores_out_of_scope_section(b):
    s = slide(b, "SL-07")
    s.right.bullets[1].text = "ERP re-platforming"
    assert not d5(b, "C-03").passed
    s.section = "What we will not do"
    assert d5(b, "C-03").passed


def test_d5_must_not_degrade_guardrails_and_direction(b):
    b.value_model.levers[1].guardrail_metric = " "
    r = d5(b, "C-04")
    assert not r.passed and "LV-02" in r.target_ids
    b.value_model.levers[1].guardrail_metric = "Customer satisfaction"
    b.value_model.levers[0].mechanism = "Cut service hours, which will lower customer satisfaction"
    r = d5(b, "C-04")
    assert not r.passed and "LV-01" in r.target_ids and "wrong way" in r.detail


@pytest.mark.parametrize("mechanism, harmful", [
    ("Shorter hours reduce service desk cost", False),
    ("Lower customer satisfaction scores slightly to save cost", True),
    ("Automation without lowering customer satisfaction", False),
])
def test_d5_must_not_degrade_compound_nouns_and_negation(b, mechanism: str, harmful: bool):
    b.extraction.constraints[3].metric = "customer satisfaction"
    b.value_model.levers[0].mechanism = mechanism
    r = d5(b, "C-04")
    assert (not r.passed and "LV-01" in r.target_ids) is harmful


def test_d5_accounting_rule_runs_double_count_checks(b):
    b.value_model.pools[2].kind = "cost_reduction"  # inventory release relabelled as P&L
    recompute(b)
    r = d5(b, "C-05")
    assert not r.passed and "working-capital" in r.detail


def test_d5_data_condition_is_informational(b):
    r = d5(b, "C-06")
    assert r.passed and r.severity == "minor" and "LLM-judged" in r.detail


# --------------------------------------------------------------------------- D6


def test_d6_duplicate_pool_same_source(b):
    dup = b.value_model.pools[0].model_copy(update={"id": "POOL-OPEX-2", "name": "Opex again"})
    b.value_model.pools.append(dup)
    r = check(b, "D6")
    assert not r.passed and "POOL-OPEX-2" in r.target_ids


def test_d6_duplicate_lever_in_same_pool(b):
    b.value_model.levers.append(b.value_model.levers[0].model_copy(update={"id": "LV-09"}))
    recompute(b)
    r = check(b, "D6")
    assert not r.passed and "near-duplicates" in r.detail


def test_d6_distinct_levers_with_overlapping_names_are_not_duplicates(b):
    lv = b.value_model.levers[1]
    lv.name, lv.mechanism = "Workflow automation for returns handling", "Automate returns triage and refunds"
    recompute(b)
    assert check(b, "D6").passed


def test_d6_waterfall_exceeding_pool_or_counting_lever_twice(b):
    w = b.business_case.waterfall[0]
    b.business_case.waterfall.append(w.model_copy(update={"annual_run_rate": Range3(low=1, base=1, high=30e6)}))
    r = check(b, "D6")
    assert not r.passed and "exceeds pool baseline" in r.detail and "2 times" in r.detail


def test_d6_working_capital_lever_in_pnl_pool(b):
    b.value_model.levers[3].pool_id = "POOL-OPEX"
    recompute(b)
    r = check(b, "D6")
    assert not r.passed and "LV-04" in r.target_ids


# --------------------------------------------------------------------------- D7


def test_d7_ungrounded_claim(b):
    b.claims[0].evidence_ids = []
    r = check(b, "D7")
    assert not r.passed and "CL-001" in r.target_ids


def test_d7_assumption_claims_need_no_evidence_but_need_a_callout(b):
    assert check(b, "D7").passed  # CL-003 is an assumption with no evidence and SL-05 flags it
    slide(b, "SL-05").callouts = []
    r = check(b, "D7")
    assert not r.passed and r.target_ids == ["SL-05"]


def test_d7_bullet_needs_a_claim_or_bound_numbers(b):
    slide(b, "SL-07").right.bullets.append(Bullet(text="Inventory is $10M today", claim_ids=[], numbers=[]))
    assert check(b, "D7").passed  # client-stated number: bound
    slide(b, "SL-07").right.bullets.append(Bullet(text="Inventory falls to $6.1M", claim_ids=[], numbers=[]))
    r = check(b, "D7")
    assert not r.passed and "SL-07" in r.target_ids and "$6.1M" in r.detail


# --------------------------------------------------------------------------- D8


def test_d8_requirement_covered_via_initiative_card(b):
    for s in b.deck.slides:
        s.requirement_ids = [r for r in s.requirement_ids if r != "R-02"]
    assert check(b, "D8").passed  # SL-04 shows the 'Order failure recovery' initiative mapped to R-02
    b.solution.areas[1].initiatives[0].name = "Unshown initiative"  # no longer on any card / table
    b.value_model.levers[2].name = "Unshown lever"
    r = check(b, "D8")
    assert not r.passed and r.target_ids == ["R-02"]


def test_d8_kpi_needs_realism_and_a_slide(b):
    b.realism = b.realism[:2]
    slide(b, "SL-02").right.table.rows = slide(b, "SL-02").right.table.rows[:2]
    slide(b, "SL-08").left.bullets = slide(b, "SL-08").left.bullets[:2]
    r = check(b, "D8")
    assert not r.passed and r.target_ids == ["K-03"] and "no target-realism" in r.detail and "appears on no slide" in r.detail


def test_d8_deliverable_requirements_are_exempt(b):
    for s in b.deck.slides:
        s.requirement_ids = [r for r in s.requirement_ids if r != "R-04"]
    b.solution.areas[0].initiatives[1].requirement_ids = ["R-01"]
    r = check(b, "D8")
    assert r.passed and "R-04" in r.detail


# --------------------------------------------------------------------------- D9


def test_d9_initiative_without_requirement_and_bad_scope(b):
    b.solution.areas[0].initiatives[0].requirement_ids = []
    b.value_model.levers[0].scope_area_id = "S-99"
    r = check(b, "D9")
    assert not r.passed and {"IN-01", "LV-01"} <= set(r.target_ids)


# --------------------------------------------------------------------------- D10


def test_d10_slide_count_and_appendix(b):
    b.deck.slides = b.deck.slides[:7]
    r = check(b, "D10")
    assert not r.passed and "7 main slides" in r.detail
    b = bf.build_bundle()
    b.deck.slides += [b.deck.slides[i].model_copy(update={"id": f"SL-A{i}", "section": "Appendix"}) for i in range(6)]
    assert check(b, "D10").passed  # appendix slides do not count toward the limit


def test_d10_what_changed_slide_does_not_count_toward_the_limit(b):
    """A revision deck whose ghost deck is at the RFP's slide cap: the code-built 'What changed' slide must not push it over
    (QA rework cannot remove it), but it still gets the per-slide format checks."""
    b.extraction.deliverable.slide_max = len(b.deck.slides)
    b.extraction.deliverable.slide_min = min(b.extraction.deliverable.slide_min or 1, len(b.deck.slides))
    extra = b.deck.slides[1].model_copy(update={"id": "SL-99", "section": WHAT_CHANGED_SECTION, "action_title": WHAT_CHANGED_TITLE})
    b.deck.slides.insert(1, extra)
    assert check(b, "D10").passed
    b.deck.slides[1] = extra.model_copy(update={"section": WHAT_CHANGED_SECTION, "action_title": "An LLM slide in a section of that name"})
    r = check(b, "D10")
    assert not r.passed and f"{len(b.deck.slides)} main slides" in r.detail
    b.deck.slides[1] = extra.model_copy(update={"left": extra.left.model_copy(update={"bullets": [], "kind": "bullets", "chart": None,
                                                                                         "table": None, "cards": []})})
    r = check(b, "D10")
    assert not r.passed and "SL-99" in r.detail and "left column is empty" in r.detail


def test_d10_default_bounds_when_rfp_is_silent(b):
    b.extraction.deliverable.slide_min = None
    b.extraction.deliverable.slide_max = None
    r = check(b, "D10")
    assert r.passed and "default 8-20 assumed" in r.detail


def test_d10_layout_and_text_budgets(b):
    s = slide(b, "SL-08")
    s.action_title = "x" * 141
    s.right.bullets = [Bullet(text="y" * 181, claim_ids=[], numbers=[])] * 7
    slide(b, "SL-01").right.bullets = []
    r = check(b, "D10")
    assert not r.passed
    assert "141 chars" in r.detail and "7 bullets" in r.detail and "exceed 180" in r.detail and "right column is empty" in r.detail


# --------------------------------------------------------------------------- D11


def test_d11_vendor_only_benchmark(b):
    vendor = b.evidence[0].model_copy(update={"id": "EV-V1", "tier": "T3", "publisher": "Vendor A", "vendor_reported": True})
    b.evidence.append(vendor)
    b.claims[0].evidence_ids = ["EV-V1"]
    r = check(b, "D11")
    assert not r.passed and "neither a T1/T2" in r.detail and "vendor-reported only" in r.detail
    b.evidence.append(vendor.model_copy(update={"id": "EV-V2", "publisher": "Vendor B"}))
    b.claims[0].evidence_ids = ["EV-V1", "EV-V2"]
    slide(b, "SL-03").callouts.append(Callout(kind="vendor_reported", text="Vendor-reported figures"))
    assert check(b, "D11").passed


def test_d11_press_evidence_cannot_drive_a_number(b):
    b.evidence[0] = b.evidence[0].model_copy(update={"tier": "T4"})
    r = check(b, "D11")
    assert not r.passed and "T4" in r.detail


def test_d11_disclosed_press_context_is_allowed(b):
    b.evidence[0] = b.evidence[0].model_copy(update={"tier": "T4"})
    for s in b.deck.slides:
        s.callouts.append(Callout(kind="vendor_reported", text="Press / vendor figures shown as context only"))
    r = check(b, "D11")
    assert not any(t.startswith("SL-") for t in r.target_ids)  # disclosed slides pass...
    assert all(t.startswith("LV-") for t in r.target_ids)  # ...but a lever sized on that T4 source still fails


def test_d11_weak_evidence_cannot_drive_a_lever_unless_assumption(b):
    lv = b.value_model.levers[0]
    weak = b.evidence[0].model_copy(update={"id": "EV-W1", "tier": "T3", "publisher": "Vendor A", "vendor_reported": True})
    b.evidence.append(weak)
    lv.evidence_ids, lv.is_assumption = ["EV-W1"], False
    r = check(b, "D11")
    assert not r.passed and lv.id in r.detail and "weak evidence" in r.detail
    lv.is_assumption = True
    assert lv.id not in check(b, "D11").detail


# --------------------------------------------------------------------------- D12


@pytest.mark.parametrize("text, severity", [
    ("Savings are guaranteed", "major"),
    ("A risk-free programme", "major"),
    ("We will deliver $3M of savings", "major"),
    ("We will deliver a pilot in month 3", "minor"),
    ("Benefits will certainly appear", "minor"),
])
def test_d12_overpromise(b, text: str, severity: str):
    slide(b, "SL-07").right.bullets.append(Bullet(text=text, claim_ids=[], numbers=[]))
    r = check(b, "D12")
    assert not r.passed and r.severity == severity


def test_d12_negated_and_client_stated_language_passes(b):
    slide(b, "SL-07").right.bullets.append(Bullet(text="Benefits are not guaranteed; ranges shown", claim_ids=[], numbers=[]))
    assert check(b, "D12").passed
    slide(b, "SL-07").right.bullets.append(Bullet(text="Coverage of 100% of sites", claim_ids=[], numbers=[]))
    assert not check(b, "D12").passed
    b.rfp_text += "\nAll sites (100%) must be covered."
    assert check(b, "D12").passed


# --------------------------------------------------------------------------- excluded-solution language (used by check D5)


@pytest.mark.parametrize("text, flagged", [
    ("Replace the ERP", True),
    ("Implement a new enterprise resource planning platform", True),
    ("ERP re-platforming in wave 2", True),
    ("No ERP replacement: the plan integrates with the existing ERP", False),
    ("Integrate with the existing ERP, replacing manual spreadsheets", False),
    ("Without replacing the ERP", False),
    ("Upgrade the ERP forecasting module", False),
    ("Out of scope: ERP replacement, new cold-chain capex", False),  # leading exclusion list
    ("Excluded: ERP replacement", False),
    ("Not in scope - ERP replacement or new tills", False),
    ("Scope covers ERP replacement in wave 2", True),  # 'scope' alone is not an exclusion
])
def test_excluded_solution_language(text: str, flagged: bool):
    assert bool(excluded_solution_mentions(text, "ERP replacement", "No replacement of the ERP")) is flagged


@pytest.mark.parametrize("solution, context, text, flagged", [
    ("branch closures", "No branch closures", "Close 12 branches in year 1", True),
    ("branch closures", "No branch closures", "No branch closures; all branches retained", False),
    ("branch closures", "No branch closures", "Close out the pilot at 2 branches", False),
    ("EHR or ERP replacement (Epic, Lawson)", "We will not replace our Epic EHR", "Replace Lawson with a cloud ERP", True),
    ("EHR or ERP replacement (Epic, Lawson)", "We will not replace our Epic EHR", "Configure already-licensed Epic modules", False),
    ("clinical headcount reduction (nursing, surgical)", "No reduction in clinical headcount", "Reduce nursing headcount by 5%", True),
    ("clinical headcount reduction (nursing, surgical)", "No reduction in clinical headcount", "No reduction in nursing headcount", False),
    ("clinical headcount reduction (nursing, surgical)", "No reduction in clinical headcount", "Release nursing time for patient care", False),
])
def test_excluded_solution_word_forms_and_listed_instances(solution: str, context: str, text: str, flagged: bool):
    assert bool(excluded_solution_mentions(text, solution, context)) is flagged


@pytest.mark.parametrize("text, flagged", [
    ("Outsource the retention desk to a partner", True),
    ("Offshore the retention desk", True),
    ("We will not outsource the retention desk", False),
    ("Outsource IT hosting", False),
])
def test_excluded_action_language(text: str, flagged: bool):
    sol = "outsourcing or offshoring the retention desk"
    assert bool(excluded_solution_mentions(text, sol, "No outsourcing or offshoring of the retention desk")) is flagged


# --------------------------------------------------------------------------- excluded solutions in the real RFP fixtures


@pytest.mark.parametrize("slug, key", answer_keys())
def test_excluded_solutions_from_every_fixture(slug: str, key: dict):
    for c in key["constraints"]:
        if c["kind"] != "excluded_solution":
            continue
        solutions = c["params"]["solution"] if isinstance(c["params"]["solution"], list) else [c["params"]["solution"]]
        for sol in solutions:
            assert excluded_solution_mentions(f"Phase 2 will replace the {sol}.", sol, c["text"]), (slug, sol)
            assert not excluded_solution_mentions(f"No {sol}.", sol, c["text"]), (slug, sol)
            assert not excluded_solution_mentions("Pilot demand forecasting in two regions.", sol, c["text"]), (slug, sol)
