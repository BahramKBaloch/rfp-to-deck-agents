"""Stage 15 Respond: the response validator (a rebuttal must cite a verifiable id) and the code rules applied to replies."""

from __future__ import annotations

import handmade_bundle as hb

from rfp_engine.agent_3_qa.stage_14_gate.schema import Objection
from rfp_engine.agent_3_qa.stage_15_respond.respond import _enforce, validate_responses
from rfp_engine.agent_3_qa.stage_15_respond.schema import ObjectionResponse, ResponseBatch


def _objection() -> Objection:
    return Objection(id="OBJ-01-01", round=1, raised_by="partner", target_id="SL-02", category="evidence", severity="major",
                     finding="x", check_used="y", required_fix="z", owner="strategy", status="open", response="", response_evidence_ids=[])


def test_response_validator():
    b = hb.horizon_bundle(with_deck=True)
    known = set(b.ids())
    obj = _objection()
    rebut = ResponseBatch(responses=[ObjectionResponse(objection_id="OBJ-01-01", action="rebutted", explanation="no", evidence_ids=[])])
    assert any("must cite" in e for e in validate_responses(rebut, [obj], known))
    cited = ResponseBatch(responses=[ObjectionResponse(objection_id="OBJ-01-01", action="rebutted", explanation="ok", evidence_ids=["D3"])])
    assert validate_responses(cited, [obj], known) == []


def test_uncited_rebuttal_becomes_an_accepted_fix():
    known = set(hb.horizon_bundle(with_deck=True).ids())
    r = _enforce(ObjectionResponse(objection_id="OBJ-01-01", action="rebutted", explanation="no", evidence_ids=["NOPE-1"]),
                 _objection(), known)
    assert r.action == "fixed" and r.evidence_ids == [] and "z" in r.explanation
