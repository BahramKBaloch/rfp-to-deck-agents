"""Stage 02 · Constraints — Agent 1 · Research & Analysis

What it does: Reviews the client's constraints for conflicts and ambiguities and lists the assumptions we will make.
Conflicts are flagged, never silently resolved. (The constraints were typed by 01_intake; QA checks them as D5 in
12_checks.)
Why:     Blocks scope creep and overpromising: RFP limits (budget cap, deadline, excluded solutions, must-not-degrade
         metrics) become typed rules code can check, and conflicts or ambiguities are flagged instead of silently
         resolved.
Reads:   01_extraction (constraints, client, kpis, scope_areas, deliverable, open_questions)
Writes:  02_constraint_review
Kind:    llm+code — LLM flags conflicts; code cleans ids and adds any ambiguous constraint the LLM left out
Prompt:  prompt.md
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rfp_engine.core.stage import Stage

if TYPE_CHECKING:
    from rfp_engine.runner import GraphState, Run


STAGE = Stage(
    id="02_constraints", number=2, agent="research", title="Constraints", kind="llm+code",
    reads=("01_extraction.constraints", "01_extraction.client", "01_extraction.kpis", "01_extraction.scope_areas",
           "01_extraction.deliverable", "01_extraction.open_questions"),
    writes=("02_constraint_review",),
    prompts=("02_constraints",),
)


def run(run: Run, state: GraphState) -> None:
    """Review the constraints for conflicts and ambiguities (review.py writes the artifact)."""
    from rfp_engine.agent_1_research.stage_02_constraints.review import review_constraints

    run.bundle.constraint_review = review_constraints(run.ctx, run.bundle.extraction)
