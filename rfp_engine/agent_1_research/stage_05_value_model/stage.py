"""Stage 05 · Value model — Agent 1 · Research & Analysis

What it does: The LLM proposes value pools, levers and cost lines; the pure-Python value engine (engine.py) then computes
the business case (run-rate, cumulative benefit, ROI, payback) without double counting.
Why:     An evidence-backed business case with no invented numbers: the LLM proposes value levers, pure Python computes
         benefits, cost vs budget cap, ROI and payback.
Reads:   01_extraction, 03_issue_tree, 04_evidence, QA feedback; a revision run's first pass also reads the parent run's
         05_value_model and revises it for the client's change only (another run's artifact, so not in the contract)
Writes:  05_value_model, 05_business_case
Kind:    llm+code — LLM proposes levers; the pure-Python value engine computes the business case
Prompt:  prompt.md
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rfp_engine.agent_3_qa.stage_14_gate.schema import Objection
from rfp_engine.core.stage import Stage

if TYPE_CHECKING:
    from rfp_engine.runner import GraphState, Run


STAGE = Stage(
    id="05_value_model", number=5, agent="research", title="Value model", kind="llm+code",
    reads=("01_extraction", "03_issue_tree", "04_evidence", "feedback"),
    writes=("05_value_model", "05_business_case"),
    prompts=("05_value_model",),
)


def run(run: Run, state: GraphState) -> None:
    """LLM proposes the value model; the value engine computes the business case (one corrective re-ask if it rejects it)."""
    from rfp_engine.agent_1_research.stage_05_value_model.engine import compute_business_case
    from rfp_engine.agent_1_research.stage_05_value_model.value_model import propose_value_model

    fb = run.feedback({"research", "value"})
    b = run.bundle
    change = run.revision_feedback("value", state.get("round", 0))
    if change:  # revision run, first pass: revise the parent's value model for the client's change only
        draft = propose_value_model(run.ctx, b.extraction, b.issue_tree, b.evidence, change,
                                    previous=run.parent_artifact("05_value_model"))
    else:
        draft = propose_value_model(run.ctx, b.extraction, b.issue_tree, b.evidence, fb or None)
    try:
        bc = compute_business_case(draft, b.extraction)
    except ValueError as e:  # e.g. lever references an unknown pool -> one corrective re-ask
        run.ctx.warn(STAGE.agent, STAGE.id, f"Value engine rejected the draft: {e} - asking Research to correct it")
        # this note is shown to the LLM as feedback, so its text (incl. target_id "value_model") must not change
        note = Objection(id="OBJ-VE", round=state.get("round", 0), raised_by="deterministic", target_id="value_model", category="double_count",
                         severity="blocker", finding=str(e), check_used="value engine", required_fix="Fix pool/lever references",
                         owner="value", status="fixed", response="", response_evidence_ids=[])
        draft = propose_value_model(run.ctx, b.extraction, b.issue_tree, b.evidence, (change or fb or []) + [note])
        bc = compute_business_case(draft, b.extraction)
    b.value_model, b.business_case = draft, bc
    run.ctx.store.write_artifact("05_value_model", draft)
    run.ctx.store.write_artifact("05_business_case", bc)
    cur = b.extraction.client.currency
    from rfp_engine.core.format import money

    cap = f" vs cap {money(bc.budget_cap, cur)}" if bc.budget_cap else ""
    run.ctx.say(STAGE.agent, STAGE.id, f"Value engine: run-rate {money(bc.annual_run_rate_total.base, cur)}/yr (base), "
                f"cost {money(bc.costs_total, cur)}{cap}, ROI {bc.roi_horizon.base:.1f}x over {bc.horizon_months} months")
