"""Stage 13 Critique: the critique validator."""

from __future__ import annotations

import handmade_bundle as hb

from rfp_engine.agent_3_qa.stage_13_critique.critics import CRITERIA, DECK_TARGET, validate_critique
from rfp_engine.agent_3_qa.stage_13_critique.schema import Critique, ObjectionDraft, RubricScore


def test_critique_validator():
    b = hb.horizon_bundle(with_deck=True)
    known = set(b.ids())
    rubric = [RubricScore(criterion=c, rationale="ok", score=4) for c in CRITERIA]
    good = Critique(persona_summary="fine", rubric=rubric, would_sign=True, objections=[
        ObjectionDraft(target_id="SL-02", category="evidence", severity="major", finding="40% unbound", check_used="SL-02",
                       required_fix="bind it")])
    assert validate_critique(good, known) == []
    bad = good.model_copy(update={"rubric": rubric[:5], "objections": [good.objections[0].model_copy(update={"target_id": "SL-99",
                                                                                                             "severity": "blocker"})]})
    errors = validate_critique(bad, known)
    assert any("missing criterion" in e for e in errors)
    assert any("SL-99" in e for e in errors)
    assert any("would_sign" in e for e in errors)
    assert DECK_TARGET == "DECK"
