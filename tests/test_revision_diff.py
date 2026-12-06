"""Revision 'What changed' slide (rfp_engine/revision/diff.py): it must pass the real QA checks D1-D12 in a deck,
show old -> new values phrased as the client's change request, and sit right after the executive summary."""

from __future__ import annotations

import bundle_factory as bf

from rfp_engine.agent_1_research.stage_01_intake.schema import Requirement, RFPExtraction
from rfp_engine.agent_1_research.stage_05_value_model.engine import compute_business_case
from rfp_engine.agent_2_strategy.stage_10_slides.schema import DeckSpec, SlideSpec
from rfp_engine.agent_3_qa.stage_12_checks.checks import run_checks
from rfp_engine.agent_3_qa.stage_12_checks.d10_format import MAX_BULLET_CHARS, MAX_BULLETS
from rfp_engine.core.context import ArtifactBundle
from rfp_engine.revision.diff import extraction_diff, place_what_changed, what_changed_slide

CHANGE_REQUEST = (
    "Customer satisfaction target is lowered from 85% to 82%.\n"
    "Total investment must not exceed $6M over three years.\n"
    "Report monthly on benefits realised.\n"
)


def _revision() -> tuple[ArtifactBundle, dict]:
    """A revision of the valid factory bundle: one KPI target, the budget cap and one new requirement changed."""
    parent = bf.build_bundle()
    old: RFPExtraction = parent.extraction
    new = old.model_copy(deep=True)
    new.kpis[1] = new.kpis[1].model_copy(update={"target": 82.0})
    cap_text = "Total investment must not exceed $6M over three years"
    new.constraints[0] = new.constraints[0].model_copy(update={"amount": 6e6, "text": cap_text, "source_quote": cap_text})
    new.requirements.append(Requirement(id="R-05", text="Report monthly on benefits realised", category="scope", scope_area_id="S-01",
                                        must_have=True, source_quote="Report monthly on benefits realised"))
    text = parent.rfp_text + "\n\n## CLIENT CHANGE REQUEST (received after the first proposal)\n\n" + CHANGE_REQUEST
    b = ArtifactBundle(rfp_text=text, extraction=new, sources=parent.sources, evidence=parent.evidence, claims=parent.claims,
                       value_model=parent.value_model, business_case=compute_business_case(parent.value_model, new),
                       realism=parent.realism, solution=parent.solution, storyline=parent.storyline)
    b.deck = bf.deck(b)
    return b, extraction_diff(old, new)


def _with_slide(b: ArtifactBundle, diff: dict) -> SlideSpec:
    slide = what_changed_slide(diff, b, order=len(b.deck.slides) + 1)
    assert slide is not None
    b.deck = place_what_changed(b.deck, slide)
    return next(s for s in b.deck.slides if s.section == slide.section)


def _failures(b: ArtifactBundle) -> list[str]:
    return [f"{r.check_id}: {r.detail}" for r in run_checks(b) if not r.passed]


def test_what_changed_slide_passes_all_deterministic_checks() -> None:
    b, diff = _revision()
    assert any("R-05" in f for f in _failures(b))  # without the slide the new requirement is uncovered (D8)
    s = _with_slide(b, diff)
    assert _failures(b) == []
    assert not [r for r in run_checks(b) if s.id in r.target_ids]


def test_old_values_shown_and_bound_to_client_text_not_assumptions() -> None:
    b, diff = _revision()
    s = _with_slide(b, diff)
    left = [bl.text for bl in s.left.bullets]
    assert any("target 85% → 82%" in t for t in left)
    assert any("amount $5M → $6M" in t and "Total investment must not exceed" in t for t in left)
    assert any(t.startswith("Client added requirement: Report monthly") for t in left)
    assert all(t.startswith("Client ") for t in left)  # phrased as the client's change request
    sources = [n.source for bl in s.left.bullets for n in bl.numbers]
    assert "K-02" in sources and "C-01" in sources and not any(x.startswith("ASSUMPTION:") for x in sources)
    assert [c.kind for c in s.callouts] == ["client_ask"]
    assert {"K-02", "C-01", "R-05"} <= set(s.requirement_ids)
    assert any("reassessed" in bl.text for bl in s.right.bullets)  # the changed KPI's realism verdict


def test_old_value_the_client_never_wrote_is_flagged_as_assumption() -> None:
    b = bf.build_bundle()
    diff = {"added": [], "removed": [], "modified": [{"kind": "kpi", "old_id": "K-02", "new_id": "K-02", "name": "Customer satisfaction",
                                                       "changes": {"target": [87.0, 85.0]}}]}
    s = _with_slide(b, diff)
    refs = {n.display: n.source for bl in s.left.bullets for n in bl.numbers}
    assert refs == {"85%": "K-02", "87%": "ASSUMPTION:previous-K-02"}
    assert "assumption" in [c.kind for c in s.callouts]
    assert _failures(b) == []


def test_bullets_stay_within_format_budgets() -> None:
    b = bf.build_bundle()
    many = {f: [1.0, 2.0] for f in ("baseline", "target", "threshold", "amount")} | {"unit": ["pct", "pts"], "direction": ["up", "down"],
                                                                                     "horizon_months": [36, 24], "currency": ["", "USD"]}
    modified = [{"kind": "kpi", "old_id": "K-01", "new_id": "K-01", "name": "A very long KPI name " * 6, "changes": many}]
    added = [{"kind": "requirement", "new_id": f"R-9{i}", "name": f"New requirement number {i}"} for i in range(8)]
    s = what_changed_slide({"added": added, "removed": [], "modified": modified}, b, order=9)
    assert s is not None and len(s.left.bullets) == MAX_BULLETS and len(s.right.bullets) <= MAX_BULLETS
    assert all(len(bl.text) <= MAX_BULLET_CHARS for col in (s.left, s.right) for bl in col.bullets)
    assert "more)" in s.left.bullets[0].text and s.left.bullets[-1].text == "Plus 4 further changes in the change request"


def test_removed_constraint_reads_as_its_wording() -> None:
    b = bf.build_bundle()
    diff = {"added": [], "modified": [], "removed": [{"kind": "constraint", "old_id": "C-09", "name": "time_to_value Benefits within a quarter"}]}
    s = what_changed_slide(diff, b, order=9)
    assert s is not None and s.left.bullets[0].text == "Client dropped constraint: Benefits within a quarter"
    assert what_changed_slide({"added": [], "removed": [], "modified": []}, b, order=9) is None


def _deck(archetypes: list[str]) -> DeckSpec:
    base = bf.build_bundle().deck.slides[0]
    slides = [base.model_copy(update={"id": f"SL-{i:02d}", "order": i, "archetype": a, "section": f"S{i}"})
              for i, a in enumerate(archetypes, start=1)]
    return DeckSpec(title="t", subtitle="", client_name="c", slides=slides)


def test_place_after_exec_summary_keeps_ids_and_renumbers_order() -> None:
    b, diff = _revision()
    slide = what_changed_slide(diff, b, order=99)
    deck = place_what_changed(_deck(["title", "exec_summary", "two_text", "risks"]), slide)
    assert [s.id for s in deck.slides] == ["SL-01", "SL-02", "SL-05", "SL-03", "SL-04"]  # ids address ghost slides: unchanged
    assert [s.order for s in deck.slides] == [1, 2, 3, 4, 5]
    again = place_what_changed(deck, slide)  # idempotent: replaced, not duplicated
    assert [(s.id, s.order) for s in again.slides] == [(s.id, s.order) for s in deck.slides]


def test_place_falls_back_to_after_the_cover() -> None:
    b, diff = _revision()
    slide = what_changed_slide(diff, b, order=1)
    by_section = _deck(["title", "two_text", "risks"])
    by_section.slides[2] = by_section.slides[2].model_copy(update={"section": "Executive summary"})
    assert [s.id for s in place_what_changed(by_section, slide).slides] == ["SL-01", "SL-02", "SL-03", "SL-04"]
    assert [s.id for s in place_what_changed(_deck(["title", "two_text"]), slide).slides] == ["SL-01", "SL-03", "SL-02"]
    only = place_what_changed(DeckSpec(title="t", subtitle="", client_name="c", slides=[]), slide)
    assert [(s.id, s.order) for s in only.slides] == [("SL-01", 1)]
