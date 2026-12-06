"""Stage 08 · Solution — Agent 2 · Strategy & Storyboarding

What it does: Designs the solution: initiatives per scope area, quick wins inside the time-to-value window, what we will
not do, risks and roadmap notes.
Why:     The "what we will do": initiatives per scope area, quick wins inside the time-to-value window, roadmap and
         risks - each mapped to a requirement (no scope creep).
Reads:   01_extraction, 05_value_model, 07_storyline, 02_constraint_review, QA feedback; a revision run's first pass also
         reads the parent run's 08_solution and revises it for the client's change only (not in the contract)
Writes:  08_solution
Kind:    llm+code — code validates (one repair round), drops unknown ids and adds any excluded solution the LLM left out
         of scope
Prompt:  prompt.md
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rfp_engine.core.stage import Stage

if TYPE_CHECKING:
    from rfp_engine.runner import GraphState, Run


STAGE = Stage(
    id="08_solution", number=8, agent="strategy", title="Solution", kind="llm+code",
    reads=("01_extraction", "05_value_model", "07_storyline", "02_constraint_review", "feedback"),
    writes=("08_solution",),
    prompts=("08_solution",),
)


def run(run: Run, state: GraphState) -> None:
    """Design the solution plan, taking accepted QA objections for Strategy into account."""
    from rfp_engine.agent_2_strategy.stage_08_solution.solution import build_solution

    change = run.revision_feedback("strategy", state.get("round", 0))
    if change:  # revision run, first pass: revise the parent's plan for the client's change only
        run.bundle.solution = build_solution(run.ctx, run.bundle, change, previous=run.parent_artifact("08_solution"))
    else:
        run.bundle.solution = build_solution(run.ctx, run.bundle, run.feedback({"strategy"}) or None)
    run.ctx.store.write_artifact("08_solution", run.bundle.solution)
