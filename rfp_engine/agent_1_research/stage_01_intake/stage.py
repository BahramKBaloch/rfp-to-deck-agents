"""Stage 01 · Intake — Agent 1 · Research & Analysis

What it does: Reads the RFP and has the LLM extract the client profile, KPIs, constraints, scope areas, requirements and the
deliverable spec, each with a verbatim quote. Code then checks every quote against the RFP and the KPI arithmetic.
In a revision run it instead patches the parent run's brief with the client's change request (revise.py), so
untouched items stay identical, and compares the two.
Why:     Everything downstream is built on the client's own words: turns any RFP into KPIs, constraints, scope and
         deliverable, each with a verbatim quote code re-finds in the RFP (grounding, no hallucinated requirements).
Reads:   RFP text; a revision run also reads the parent run's 01_extraction (another run's artifact, so not in the
         contract)
Writes:  01_extraction, 01_intake_report; a revision run also writes 01_revision_diff (not in the contract: it compares
         two runs, so it must never be copied from a parent run) and puts the change request and a one-line-per-item
         summary of that diff in 01_extraction.client_changes, so every later stage sees what the client changed
Kind:    llm+code — LLM extracts (two parallel calls); code verifies every quote and the KPI arithmetic
Prompt:  prompt.md, prompt_revise.md
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rfp_engine.agent_1_research.stage_01_intake.schema import RFPExtraction
from rfp_engine.core.context import ArtifactBundle
from rfp_engine.core.stage import Stage

if TYPE_CHECKING:
    from rfp_engine.runner import GraphState, Run


STAGE = Stage(
    id="01_intake", number=1, agent="research", title="Intake", kind="llm+code",
    reads=("rfp_text",),
    writes=("01_extraction", "01_intake_report"),
    prompts=("01_intake", "01_intake.revise"),
)


def run(run: Run, state: GraphState) -> None:
    """Extract the RFP. In a revision run: patch the parent's brief with the change request, then diff the two."""
    from rfp_engine.agent_1_research.stage_01_intake.extract import run_intake

    parent_ex = None
    if run.parent:
        parent_ex = RFPExtraction.model_validate(run.parent.read_artifact("01_extraction"))
    patch_parent = parent_ex if parent_ex is not None and run.ctx.config.change_request else None
    ex = run_intake(run.ctx, parent=patch_parent)
    if parent_ex is not None:
        from rfp_engine.revision.diff import extraction_diff

        diff = extraction_diff(parent_ex, ex)
        run.ctx.store.write_artifact("01_revision_diff", diff)
        run.ctx.say(STAGE.agent, STAGE.id, f"Revision: {len(diff['added'])} added · {len(diff['removed'])} removed · "
                    f"{len(diff['modified'])} modified items")
        if run.ctx.config.change_request:
            from rfp_engine.core.briefs import client_change_lines

            ex = ex.model_copy(update={"client_changes": client_change_lines(diff, ex, run.ctx.config.change_request)})
            run.ctx.store.write_artifact("01_extraction", ex)
    run.bundle = ArtifactBundle(rfp_text=run.ctx.rfp_text, extraction=ex)

