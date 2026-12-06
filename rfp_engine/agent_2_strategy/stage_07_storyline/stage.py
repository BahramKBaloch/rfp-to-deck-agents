"""Stage 07 · Storyline — Agent 2 · Strategy & Storyboarding

What it does: Writes the storyline: situation, complication, question, answer, the governing thought and 3-5 key lines
(pyramid principle), citing claim ids.
Why:     An executive deck needs one clear message: situation, complication, answer and 3-5 key lines (pyramid
         principle).
Reads:   01_extraction, 06_realism, 05_business_case, 03_issue_tree, 06_claims
Writes:  07_storyline
Kind:    llm — code validates (one repair round) and drops unknown claim ids
Prompt:  prompt.md
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rfp_engine.core.stage import Stage

if TYPE_CHECKING:
    from rfp_engine.runner import GraphState, Run


STAGE = Stage(
    id="07_storyline", number=7, agent="strategy", title="Storyline", kind="llm",
    reads=("01_extraction", "06_realism", "05_business_case", "03_issue_tree", "06_claims"),
    writes=("07_storyline",),
    prompts=("07_storyline",),
)


def run(run: Run, state: GraphState) -> None:
    """Write the storyline (situation, complication, question, answer and key lines)."""
    from rfp_engine.agent_2_strategy.stage_07_storyline.storyline import build_storyline

    run.bundle.storyline = build_storyline(run.ctx, run.bundle)
    run.ctx.store.write_artifact("07_storyline", run.bundle.storyline)
