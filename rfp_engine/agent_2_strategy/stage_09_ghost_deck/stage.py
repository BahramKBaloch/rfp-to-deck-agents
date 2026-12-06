"""Stage 09 · Ghost deck — Agent 2 · Strategy & Storyboarding

What it does: Plans the deck as action titles only (one full-sentence message per slide), with slide count and sections
taken from the client's deliverable spec.
Why:     Consulting practice: agree the slide titles as a story before writing slides, and fix the slide count the RFP
         asked for.
Reads:   01_extraction (deliverable), 07_storyline, 08_solution, 06_realism; a revision run also reads the parent run's
         09_ghost_deck and revises it for the client's change only (not in the contract)
Writes:  09_ghost_deck
Kind:    llm — code checks slide count, sections and numbers in titles (one repair round) and renumbers the slides
Prompt:  prompt.md
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rfp_engine.core.stage import Stage

if TYPE_CHECKING:
    from rfp_engine.runner import GraphState, Run


STAGE = Stage(
    id="09_ghost_deck", number=9, agent="strategy", title="Ghost deck", kind="llm",
    reads=("01_extraction.deliverable", "07_storyline", "08_solution", "06_realism"),
    writes=("09_ghost_deck",),
    prompts=("09_ghost_deck",),
)


def run(run: Run, state: GraphState) -> None:
    """Plan the deck as one action title per slide."""
    from rfp_engine.agent_2_strategy.stage_09_ghost_deck.ghost import build_ghost_deck

    change = run.revision_feedback("strategy", state.get("round", 0))
    if change:  # revision run: revise the parent's ghost deck for the client's change only (keeps the slide plan stable)
        run.bundle.ghost_deck = build_ghost_deck(run.ctx, run.bundle, change, previous=run.parent_artifact("09_ghost_deck"))
    else:
        run.bundle.ghost_deck = build_ghost_deck(run.ctx, run.bundle, None)
    run.ctx.store.write_artifact("09_ghost_deck", run.bundle.ghost_deck)
