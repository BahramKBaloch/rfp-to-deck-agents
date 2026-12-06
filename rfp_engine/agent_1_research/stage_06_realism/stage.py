"""Stage 06 · Realism — Agent 1 · Research & Analysis

What it does: Judges whether each client KPI target is realistic given the evidence and the business case, and derives
the claims the deck may make (claims.py), each linked to its evidence.
Why:     Honesty: the brief asks for "an honest view of which targets are realistic" - each KPI target is judged against
         what evidence supports, with a recommended re-based target, and the deck's allowed claims are fixed.
Reads:   01_extraction (kpis), 04_evidence, 05_business_case, 05_value_model; a revision run also reads the parent
         run's 06_realism (verdicts of KPIs the change did not touch are kept unless the new numbers contradict them)
Writes:  06_realism, 06_claims
Kind:    llm+code — LLM gives verdicts; code computes the required change, sets 'undeterminable' when a baseline or
         target is missing, and derives the claims
Prompt:  prompt.md
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rfp_engine.core.stage import Stage

if TYPE_CHECKING:
    from rfp_engine.runner import GraphState, Run


STAGE = Stage(
    id="06_realism", number=6, agent="research", title="Realism", kind="llm+code",
    reads=("01_extraction.kpis", "04_evidence", "05_business_case", "05_value_model"),
    writes=("06_realism", "06_claims"),
    prompts=("06_realism",),
)


def run(run: Run, state: GraphState) -> None:
    """Judge the realism of each KPI target, then derive the claims the deck may make."""
    from rfp_engine.agent_1_research.stage_06_realism.claims import derive_claims
    from rfp_engine.agent_1_research.stage_06_realism.realism import assess_realism

    b = run.bundle
    previous = None
    if run.parent:  # revision: anchor unchanged KPIs on the parent's verdicts (only those the change did not touch)
        parent_rd = run.parent_artifact("06_realism")
        changed = {m.get("new_id") or m.get("old_id") for m in (run.ctx.store.read_artifact("01_revision_diff") or {}).get("modified", [])}
        previous = [r for r in (parent_rd.items if parent_rd else []) if r.kpi_id not in changed] or None
    rd = assess_realism(run.ctx, b.extraction, b.evidence, b.business_case, previous)
    b.realism, b.consistency_findings = rd.items, rd.consistency_findings
    b.claims = derive_claims(b.extraction, b.evidence, b.realism, b.business_case, b.value_model)
    run.ctx.store.write_artifact("06_realism", rd)
    run.ctx.store.write_artifact("06_claims", b.claims)
    verdicts = {}
    for r in rd.items:
        verdicts[r.verdict] = verdicts.get(r.verdict, 0) + 1
    run.ctx.say("research", STAGE.id, "Target realism: " + ", ".join(f"{v} {k}" for k, v in verdicts.items()))
