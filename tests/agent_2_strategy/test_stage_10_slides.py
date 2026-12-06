"""Stage 10 Slides: the number catalog, slide batches, number binding, batch validation and slide clean-up."""

from __future__ import annotations

import handmade_bundle as hb

from rfp_engine.agent_2_strategy.stage_10_slides.catalog import normalise_ranges, number_catalog, values_match
from rfp_engine.agent_2_strategy.stage_10_slides.schema import Bullet, SlideBatch
from rfp_engine.agent_2_strategy.stage_10_slides.slides import WriterContext, autobind, batches, finalise, unbound_numbers, validate_batch
from rfp_engine.core.schemas.common import NumberRef

# --------------------------------------------------------------------------- number catalog


def test_number_catalog_sources_and_displays():
    b = hb.horizon_bundle()
    cat = number_catalog(b)
    sources = {c["source"] for c in cat}
    assert {"K-01", "K-08", "C-01", "EV-001", "EV-005"} <= sources
    assert "CALC:business_case.annual_run_rate_total.base" in sources
    assert "CALC:waterfall.LV-01.annual_run_rate.base" in sources
    assert "CALC:pool.POOL-WASTE.baseline_annual" in sources
    for c in cat:
        assert set(c) == {"source", "value", "unit", "display", "label"}
    k1 = [c["display"] for c in cat if c["source"] == "K-01"]
    assert k1 == ["$500M", "$575M"]
    ev1 = sorted(c["display"] for c in cat if c["source"] == "EV-001")
    assert ev1 == ["90%", "92%", "95%"]
    assert len({(c["source"], c["display"]) for c in cat}) == len(cat)


def test_number_catalog_second_fixture_gbp_and_missing_baseline():
    b = hb.northbridge_bundle()
    cat = number_catalog(b)
    assert [c["display"] for c in cat if c["source"] == "K-01"] == ["£38.5", "£27"]
    assert [c["display"] for c in cat if c["source"] == "C-01"] == ["£6.5M"]
    assert len([c for c in cat if c["source"] == "K-10"]) == 1  # target only; baseline missing
    assert not any(c["source"].startswith("CALC:business_case") for c in cat)


# --------------------------------------------------------------------------- batches, number binding and slide clean-up


def test_batches_are_three_to_four():
    ghost = hb.horizon_ghost()
    slides = [ghost.slides[0].model_copy(update={"order": i}) for i in range(1, 13)]
    assert [len(x) for x in batches(slides)] == [4, 4, 4]
    assert [len(x) for x in batches(slides[:10])] == [3, 4, 3]
    assert sum(len(x) for x in batches(slides[:11])) == 11


def test_slide_number_binding_and_batch_validation():
    b = hb.horizon_bundle(with_deck=True)
    bound, unbound = b.deck.slides
    assert unbound_numbers(bound) == []
    assert unbound_numbers(unbound) == ["40%"]
    ghosts = hb.horizon_ghost().slides[1:3]
    s1 = bound.model_copy(update={"order": 2})
    s2 = unbound.model_copy(update={"order": 3})
    errors = validate_batch(SlideBatch(slides=[s1, s2]), ghosts, WriterContext.from_bundle(b))
    assert any("slide 3: numbers not in the number catalog: ['40%']" in e for e in errors)
    assert not any(e.startswith("slide 2") for e in errors), errors
    assert values_match(7.13e6, 7.1e6) and not values_match(7.13e6, 7.0e6)


def test_chart_source_rule_matches_qa_check_d1():
    """A bare 'CALC' / 'CALC:' or a partial evidence id passed the writer's check but failed D1 (a blocker) in QA."""
    b = hb.horizon_bundle(with_deck=True)
    ctx = WriterContext.from_bundle(b)
    ghosts = hb.horizon_ghost().slides[1:2]
    bound = b.deck.slides[0].model_copy(update={"order": 2})
    assert not any("data_source" in e for e in validate_batch(SlideBatch(slides=[bound]), ghosts, ctx))
    for bad in ("CALC", "CALC:", "EV-0", ""):
        slide = bound.model_copy(deep=True)
        slide.left.chart.data_source = bad
        errors = validate_batch(SlideBatch(slides=[slide]), ghosts, ctx)
        assert any("chart data_source" in e for e in errors), (bad, errors)


def test_autobind_binds_forgotten_catalog_numbers_only():
    b = hb.horizon_bundle(with_deck=True)
    catalog = number_catalog(b)
    slide = b.deck.slides[1]
    col = slide.right.model_copy(update={"bullets": [Bullet(text="Base run-rate $7.1M vs a $8M cap; waste falls 40%", claim_ids=[], numbers=[])]})
    bound = autobind(slide.model_copy(update={"right": col}), catalog)
    refs = bound.right.bullets[0].numbers
    assert [(r.display, r.source) for r in refs] == [("$7.1M", "CALC:business_case.annual_run_rate_total.base"), ("$8M", "C-01")]
    assert unbound_numbers(bound) == ["40%"]
    titled = slide.model_copy(update={"action_title": "Costs of $7.9M stay inside the cap"})
    tbl = autobind(titled, catalog)  # title numbers bind on the first drawn bullet, never on the table column
    assert tbl.left.bullets == [] and tbl.right.bullets[0].numbers[-1].source == "CALC:business_case.costs_total"


def test_finalise_moves_undrawn_bullets_and_adds_assumption_callout():
    b = hb.horizon_bundle(with_deck=True)
    w = WriterContext.from_bundle(b)
    slide = b.deck.slides[0]
    assumed = next(c.id for c in b.claims if c.is_assumption)
    binding = Bullet(text="$2.3M", claim_ids=[assumed], numbers=[NumberRef(value=2.25e6, unit="currency", display="$2.3M",
                                                                             source="CALC:waterfall.LV-01.annual_run_rate.base")])
    many = [slide.right.bullets[0]] * 8
    raw = slide.model_copy(update={"left": slide.left.model_copy(update={"bullets": [binding]}),
                                   "right": slide.right.model_copy(update={"bullets": many})})
    warnings: list[str] = []
    out = finalise(raw, hb.horizon_ghost().slides[1], w, warnings)
    assert out.id == "SL-02" and out.left.bullets == [] and len(out.right.bullets) == 6
    assert "CALC:waterfall.LV-01.annual_run_rate.base" in {n.source for n in out.right.bullets[0].numbers}
    assert assumed in out.claim_ids and [c.kind for c in out.callouts] == ["assumption"]
    assert any("truncated" in x for x in warnings)


def test_realism_numbers_enter_catalog_as_assumptions():
    cat = number_catalog(hb.horizon_bundle())
    k2 = {c["display"] for c in cat if c["source"] == "ASSUMPTION:realism.K-02"}
    assert k2 == {"+1 pts", "+2 pts"}  # the unit written once applies to both ends of the range
    k7 = {c["display"] for c in cat if c["source"] == "ASSUMPTION:realism.K-07"}
    assert k7 == {"+3 pts", "+6 pts", "94%", "95%"}  # "94-95%" is a range, never -95%
    assert normalise_ranges("3 to 5 years, -12% to -22%") == "3 to 5 years, -12% to -22%"


def test_numbers_stated_in_rfp_prose_count_as_client_sourced():
    b = hb.northbridge_bundle()
    w = WriterContext.from_bundle(b)
    deck = hb.horizon_deck()
    slide = deck.slides[1].model_copy(update={"action_title": "Role changes follow 45 days of union consultation"})
    assert unbound_numbers(slide) == ["45 days", "40%"]
    assert unbound_numbers(slide, w.client_values) == ["40%"]


def test_finalise_keeps_only_ids_of_the_right_kind():
    b = hb.horizon_bundle(with_deck=True)
    w = WriterContext.from_bundle(b)
    slide = b.deck.slides[0]
    claim = b.claims[0].id
    bullet = slide.right.bullets[0].model_copy(update={"claim_ids": [claim, "EV-001", "LV-01"]})
    raw = slide.model_copy(update={"right": slide.right.model_copy(update={"bullets": [bullet]}),
                                   "claim_ids": ["K-01", claim], "evidence_ids": ["EV-001", "CL-001", "K-01"],
                                   "requirement_ids": ["R-01", "K-01", "LV-01"]})
    errors = validate_batch(SlideBatch(slides=[raw.model_copy(update={"order": 2})]), hb.horizon_ghost().slides[1:2], w)
    assert any("evidence_ids" in e and "CL-001" in e for e in errors)
    out = finalise(raw, hb.horizon_ghost().slides[1], w, [])
    assert out.right.bullets[0].claim_ids == [claim]
    assert out.claim_ids == [claim] and out.evidence_ids == ["EV-001"] and out.requirement_ids == ["R-01", "K-01"]
