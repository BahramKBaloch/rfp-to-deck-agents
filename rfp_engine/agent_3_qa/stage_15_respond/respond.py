"""LLM answers each open objection for its owner: fix it in the next round or rebut it with evidence."""

from __future__ import annotations

import re

from rfp_engine.agent_3_qa.stage_14_gate.schema import Objection
from rfp_engine.core.briefs import bundle_briefs, deck_brief, objections_brief
from rfp_engine.core.context import ArtifactBundle, RunContext
from rfp_engine.core.llm.structured import structured_checked

from .schema import ObjectionResponse, ResponseBatch

STAGE = "15_respond"
OPEN_STATUSES = ("open", "rebuttal_rejected")
CHECK_ID = re.compile(r"^D\d{1,2}$")


def _citable(cid: str, known: set[str]) -> bool:
    return cid in known or bool(CHECK_ID.match(cid))


def validate_responses(batch: ResponseBatch, objections: list[Objection], known: set[str]) -> list[str]:
    """One response per open objection; rebuttals cite at least one known evidence / artifact / check id."""
    want = {o.id for o in objections}
    got = [r.objection_id for r in batch.responses]
    errors = [f"no response for {o}" for o in sorted(want - set(got))]
    errors += [f"response for unknown objection {o}" for o in sorted(set(got) - want)]
    errors += [f"duplicate response for {o}" for o in set(got) if got.count(o) > 1]
    for r in batch.responses:
        if r.action == "rebutted" and not any(_citable(e, known) for e in r.evidence_ids):
            errors.append(f"{r.objection_id}: a rebuttal must cite at least one evidence id, artifact id or check id (D1-D12) "
                          "that proves the objection wrong; otherwise accept it as fixed")
    return errors


def _enforce(r: ObjectionResponse, obj: Objection, known: set[str]) -> ObjectionResponse:
    """Uncited rebuttals become accepted fixes; unknown ids are dropped."""
    ids = [e for e in r.evidence_ids if _citable(e, known)]
    if r.action == "rebutted" and not ids:
        return ObjectionResponse(objection_id=r.objection_id, action="fixed", evidence_ids=[],
                                 explanation=f"Rebuttal had no verifiable citation, so the objection is accepted: {obj.required_fix}")
    return r.model_copy(update={"evidence_ids": ids})


def respond(ctx: RunContext, objections: list[Objection], bundle: ArtifactBundle) -> ResponseBatch:
    """Decide fixed vs rebutted for each open objection (role 'responder'); the caller updates the ledger."""
    open_objs = [o for o in objections if o.status in OPEN_STATUSES]
    if not open_objs:
        return ResponseBatch(responses=[])
    known = set(bundle.ids())
    ctx.say("strategy", STAGE, f"Responding to {len(open_objs)} open objection(s)")
    variables = {**bundle_briefs(bundle), "deck": deck_brief(bundle.deck), "objections": objections_brief(open_objs)}
    out, _ = structured_checked(ctx, "strategy", "responder", "15_respond", ResponseBatch, stage=STAGE, variables=variables,
                                validate=lambda b: validate_responses(b, open_objs, known))
    by_id = {r.objection_id: r for r in out.responses}
    responses = []
    for o in open_objs:
        if o.id in by_id:
            responses.append(_enforce(by_id[o.id], o, known))
        else:
            ctx.warn("strategy", STAGE, f"{o.id}: no response returned; recorded as accepted")
            responses.append(ObjectionResponse(objection_id=o.id, action="fixed", evidence_ids=[],
                                               explanation=f"Accepted; the owning stage will apply: {o.required_fix}"))
    batch = ResponseBatch(responses=responses)
    n_reb = sum(1 for r in responses if r.action == "rebutted")
    ctx.say("strategy", STAGE, f"Responses: {len(responses) - n_reb} fix(es), {n_reb} rebuttal(s)")
    return batch
