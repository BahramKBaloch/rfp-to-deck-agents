"""Stage 14 · Gate — Agent 3 · Engagement Lead & QA

What it does: Turns failed checks and critic objections into the objection ledger (objections.py) and decides: pass,
revise (and which stage must rework) or force exit when the round cap is reached.
Why:     Quality gate decision in code: pass, revise (send objections to the stage that owns them) or force_exit at the
         round cap - never an LLM opinion.
Reads:   12_checks_round_N, 13_critique_partner_round_N, 13_critique_ceo_round_N, 14_objections
Writes:  14_gate_history, 14_objections
Kind:    code — no LLM
Prompt:  none
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rfp_engine.agent_3_qa.stage_13_critique.schema import Critique
from rfp_engine.agent_3_qa.stage_14_gate.schema import Objection
from rfp_engine.core.stage import Stage

if TYPE_CHECKING:
    from rfp_engine.runner import GraphState, Run


STAGE = Stage(
    id="14_gate", number=14, agent="qa", title="Gate", kind="code",
    reads=("12_checks_round_N", "13_critique_partner_round_N", "13_critique_ceo_round_N", "14_objections"),
    writes=("14_gate_history", "14_objections"),
    cacheable=False,
)


def run(run: Run, state: GraphState) -> dict:
    """Add this round's objections to the ledger and decide: pass, revise or force exit."""
    from rfp_engine.agent_3_qa.stage_12_checks.schema import CheckResult
    from rfp_engine.agent_3_qa.stage_14_gate.gate import decide
    from rfp_engine.agent_3_qa.stage_14_gate.objections import objections_from_checks, objections_from_critique

    rnd = state.get("round", 0)
    store = run.ctx.store
    checks = [CheckResult.model_validate(c) for c in store.read_artifact(f"12_checks_round_{rnd + 1}") or []]
    partner = Critique.model_validate(store.read_artifact(f"13_critique_partner_round_{rnd + 1}"))
    ceo = Critique.model_validate(store.read_artifact(f"13_critique_ceo_round_{rnd + 1}"))
    new = objections_from_checks(checks, rnd + 1)
    new += objections_from_critique(partner, "partner", rnd + 1, len(new))
    new += objections_from_critique(ceo, "ceo", rnd + 1, len(new))
    _close_rebuttals(run, new)
    run.ledger.extend(new)
    for o in new:
        store.emit("objection_raised", "qa", STAGE.id, f"[{o.severity}] {o.raised_by} → {o.target_id}: {o.finding[:220]}",
                   objection_id=o.id, severity=o.severity, owner=o.owner, category=o.category)
    max_rounds = run.ctx.config.max_qa_rounds
    g = decide(rnd + 1, checks, partner, ceo, new, max_rounds)
    run.gates.append(g)
    store.write_artifact("14_objections", run.ledger)
    store.write_artifact("14_gate_history", run.gates)
    store.emit("gate_decision", "qa", STAGE.id, f"Gate round {rnd + 1}: {g.decision.upper()} — {g.reason}", decision=g.decision,
               route_to=g.route_to, open_blockers=g.open_blockers, open_majors=g.open_majors, rubric_min=g.rubric_min)
    tr = run.ctx.tracer
    tr.score(f"gate_round_{rnd + 1}", g.decision, data_type="CATEGORICAL")
    tr.score(f"rubric_min_round_{rnd + 1}", g.rubric_min)
    tr.score(f"open_blockers_round_{rnd + 1}", float(g.open_blockers))
    run.update_manifest(gate_decisions=[x.decision for x in run.gates])
    return {"decision": g.decision}


def _close_rebuttals(run: Run, new: list[Objection]) -> None:
    """A rebutted objection is accepted unless the critic raises it again (same target & category)."""
    keys = {(o.target_id, o.category) for o in new}
    for o in run.ledger:
        if o.status == "rebutted" and (o.target_id, o.category) in keys:
            o.status = "rebuttal_rejected"
