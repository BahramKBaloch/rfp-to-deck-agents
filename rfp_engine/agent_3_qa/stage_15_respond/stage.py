"""Stage 15 · Respond — Agent 3 · Engagement Lead & QA

What it does: The authors answer each open blocker or major objection: accept it (status "fixed": the fix is made by
the rework in the next round) or rebut it, citing verifiable ids. Hosted in the QA loop, but it speaks for the authors
(Agents 1 and 2) and runs on their model family.
Why:     How the agents challenge each other: the authors must fix each objection or rebut it with evidence; failed code
         checks cannot be rebutted.
Reads:   14_objections, 10_deck_spec, all artifacts; only this round's open blockers and majors are answered, using the deck
         and a text brief of every earlier artifact
Writes:  none; it rewrites 14_objections with each answered objection's new status
Kind:    llm+code — LLM fixes or rebuts; code validates (one repair round), turns uncited rebuttals into accepted fixes and
         never lets a failed check be rebutted
Prompt:  prompt.md
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rfp_engine.agent_3_qa.stage_14_gate.schema import OWNER_AGENT
from rfp_engine.core.stage import Stage

if TYPE_CHECKING:
    from rfp_engine.runner import GraphState, Run


STAGE = Stage(
    id="15_respond", number=15, agent="qa", title="Respond", kind="llm+code",
    reads=("14_objections", "10_deck_spec", "*"),
    writes=(),
    rewrites=("14_objections",),
    prompts=("15_respond",),
    cacheable=False,
)


def run(run: Run, state: GraphState) -> dict:
    """The authors fix or rebut this round's open objections; returns where the rework loop goes next."""
    from rfp_engine.agent_3_qa.stage_15_respond.respond import respond

    rnd = state.get("round", 0)
    open_ = [o for o in run.ledger if o.round == rnd + 1 and o.status == "open" and o.severity in ("blocker", "major")]
    by_id = {o.id: o for o in open_}
    batch = respond(run.ctx, open_, run.bundle) if open_ else None
    for r in (batch.responses if batch else []):
        o = by_id.get(r.objection_id)
        if not o:
            continue
        action = "fixed" if o.raised_by == "deterministic" else r.action  # code-check failures cannot be argued away
        o.status, o.response, o.response_evidence_ids = action, r.explanation, list(r.evidence_ids)
        run.ctx.store.emit("objection_resolved", OWNER_AGENT[o.owner], STAGE.id,
                           f"{o.id} {'fix planned (re-verified next round)' if action == 'fixed' else action}: {r.explanation[:220]}",
                           objection_id=o.id, action=action)
    for o in open_:
        if o.status == "open":  # responder skipped it -> treat as accepted fix request
            o.status = "fixed"
    run.ctx.store.write_artifact("14_objections", run.ledger)
    fixed = [o for o in open_ if o.status == "fixed"]
    owners = {o.owner for o in fixed}
    if owners & {"research", "value"}:
        route = "rework_numbers"
    elif "strategy" in owners:
        route = "rework_slides"
    else:
        route = "rebuttals_only"
    slide_ids = {s.id for s in run.bundle.deck.slides} if run.bundle.deck else set()
    targets = {o.target_id for o in fixed}
    only = sorted(targets) if route == "rework_slides" and targets and targets <= slide_ids else []
    run.ctx.say("qa", STAGE.id, f"Round {rnd + 1}: {len(fixed)} objections to fix, {len(open_) - len(fixed)} rebutted → rework via {route}")
    return {"round": rnd + 1, "route": route, "only_slides": only}
