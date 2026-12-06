"""Stage 10 · Slides — Agent 2 · Strategy & Storyboarding

What it does: Writes the full slide specs from the ghost deck, a few slides per LLM call, in parallel. Every number shown
must come from the number catalog (catalog.py); code drops or binds anything else.
Why:     The deliverable's content, two columns per slide, where every number must point to its source (evidence, RFP
         figure or a CALC reference) - this is where traceability is built in.
Reads:   09_ghost_deck, 07_storyline, 06_claims, 04_evidence, 05_business_case, 06_realism, 08_solution, QA feedback;
         a revision run also reads 01_revision_diff for the 'What changed' slide (placed after the executive summary)
         and, in its first pass, revises the parent run's 10_deck_spec (matched to its 09_ghost_deck, claim ids
         translated via its 06_claims) for the client's change only (not in the contract)
Writes:  10_deck_spec, 10_slide_warnings; 10_slide_warnings lists numbers dropped or left unbound and columns truncated
Kind:    llm+code — LLM writes slides in batches; code binds every number to the catalog
Prompt:  prompt.md
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rfp_engine.core.stage import Stage

if TYPE_CHECKING:
    from rfp_engine.runner import GraphState, Run


STAGE = Stage(
    id="10_slides", number=10, agent="strategy", title="Slides", kind="llm+code",
    reads=("09_ghost_deck", "07_storyline", "06_claims", "04_evidence", "05_business_case", "06_realism", "08_solution", "feedback"),
    writes=("10_deck_spec", "10_slide_warnings"),
    prompts=("10_slides",),
)


def run(run: Run, state: GraphState) -> None:
    """Write the slide specs (all slides, or only the slides QA asked to rework); add the 'What changed' slide in a revision."""
    from rfp_engine.agent_2_strategy.stage_10_slides.slides import build_slides, parent_slides

    b = run.bundle
    only = state.get("only_slides") or None
    change = run.revision_feedback("strategy", state.get("round", 0))
    if change and not only:  # revision run, first pass: revise the parent's slides for the client's change only
        seed = parent_slides(run.parent_artifact("10_deck_spec"), run.parent_artifact("09_ghost_deck"), b.ghost_deck,
                             run.parent_artifact("06_claims"), b.claims)
        deck = build_slides(run.ctx, b, b.ghost_deck, change, None, previous=seed)
    else:
        fb = run.feedback({"strategy", "research", "value"}) or None
        deck = build_slides(run.ctx, b, b.ghost_deck, fb, only)
    if run.parent:  # every pass, also slide-only rework: build_slides keeps ghost slides only, so the slide is re-added
        from rfp_engine.revision.diff import place_what_changed, what_changed_slide

        diff = run.ctx.store.read_artifact("01_revision_diff") or {}
        slide = what_changed_slide(diff, b, order=len(deck.slides) + 1)
        if slide is not None:
            deck = place_what_changed(deck, slide)
    b.deck = deck
    run.ctx.store.write_artifact("10_deck_spec", deck)
    run.ctx.say("strategy", STAGE.id, f"{'Revised' if only else 'Drafted'} {len(only) if only else len(deck.slides)} slides")
