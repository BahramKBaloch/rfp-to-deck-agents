"""Stage 06 Realism: claims are derived deterministically from KPIs, evidence, levers and realism ranges."""

from __future__ import annotations

import handmade_bundle as hb

from rfp_engine.agent_1_research.stage_06_realism.claims import derive_claims

# --------------------------------------------------------------------------- claims


def test_claims_cover_every_source_with_stable_ids():
    b = hb.horizon_bundle()
    claims = b.claims
    assert [c.id for c in claims] == [f"CL-{i:03d}" for i in range(1, len(claims) + 1)]
    facts = [c for c in claims if c.kind == "fact"]
    assert len(facts) == len(b.extraction.kpis)
    # KPI with a T0 evidence item cites it; the others fall back to the KPI id itself
    assert facts[0].evidence_ids == ["EV-K-01"]
    assert facts[1].evidence_ids == ["K-02"]
    bench = [c for c in claims if c.kind == "benchmark"]
    assert len(bench) == len([e for e in b.evidence if e.tier != "T0"])
    vendor = next(c for c in bench if c.evidence_ids == ["EV-005"])
    assert vendor.text.startswith("Vendor-reported") and vendor.confidence == "low"
    lever_claims = [c for c in claims if c.kind == "estimate" and c.text.startswith(tuple(lv.name for lv in b.value_model.levers))]
    assert len(lever_claims) == len(b.value_model.levers)
    assumed = next(c for c in lever_claims if c.text.startswith("Dynamic markdowns"))
    assert assumed.is_assumption and assumed.evidence_ids == []
    realism_claims = [c for c in claims if "recommended target" in c.text]
    assert len(realism_claims) == len(b.realism)
    assert next(c for c in realism_claims if c.text.startswith("Forecast accuracy")).is_assumption


def test_claims_are_deterministic_and_use_client_currency():
    b = hb.horizon_bundle()
    again = derive_claims(b.extraction, b.evidence, b.realism, b.business_case, b.value_model)
    assert again == b.claims
    assert any("$7.1M" in c.text for c in b.claims)  # base run-rate headline
    nb = hb.northbridge_extraction()
    claims = derive_claims(nb, [], [], None, None)
    assert len(claims) == len(nb.kpis)
    assert "£38.5" in claims[0].text and "$" not in claims[0].text
    assert "not stated (data gap)" in claims[-1].text


def test_headline_is_assumption_when_assumed_levers_dominate():
    b = hb.horizon_bundle()
    vm = b.value_model.model_copy(update={"levers": [lv.model_copy(update={"is_assumption": True, "evidence_ids": []})
                                                     for lv in b.value_model.levers]})
    claims = derive_claims(b.extraction, b.evidence, b.realism, b.business_case, vm)
    headline = next(c for c in claims if c.text.startswith("Annual run-rate benefit"))
    assert headline.is_assumption and headline.confidence == "low"


def test_unassumed_estimates_without_evidence_become_assumptions():
    b = hb.horizon_bundle()
    vm = b.value_model.model_copy(update={
        "costs": [c.model_copy(update={"is_assumption": False, "evidence_ids": []}) for c in b.value_model.costs],
        "levers": [lv.model_copy(update={"is_assumption": False, "evidence_ids": []}) for lv in b.value_model.levers]})
    claims = derive_claims(b.extraction, b.evidence, b.realism, b.business_case, vm)
    estimates = [c for c in claims if c.kind == "estimate"]
    assert estimates and all(c.is_assumption or c.evidence_ids for c in estimates)
