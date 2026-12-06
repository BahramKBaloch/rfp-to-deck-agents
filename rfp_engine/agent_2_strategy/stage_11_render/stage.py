"""Stage 11 · Render — Agent 2 · Strategy & Storyboarding

What it does: Draws the deck spec as a 16:9 PowerPoint file with python-pptx, then converts it to PDF and slide thumbnails
and reports any layout problems.
Why:     Produces the actual 16:9 PowerPoint (plus PDF and thumbnails) the brief asks for, deterministically from the
         slide specs.
Reads:   10_deck_spec
Writes:  11_render_report, deck/; deck/ is a folder of the run: deck.pptx, deck.pdf and the slide thumbnails
Kind:    code — no LLM
Prompt:  none
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rfp_engine.core.stage import Stage

if TYPE_CHECKING:
    from rfp_engine.runner import GraphState, Run


STAGE = Stage(
    id="11_render", number=11, agent="strategy", title="Render", kind="code",
    reads=("10_deck_spec",),
    writes=("11_render_report", "deck/"),
)


def run(run: Run, state: GraphState) -> None:
    """Render the deck to deck/deck.pptx (+ PDF and thumbnails) and write the render report."""
    from rfp_engine.agent_2_strategy.stage_11_render.renderer import render_deck

    res = render_deck(run.bundle.deck, run.ctx.store.deck_dir, currency=run.bundle.extraction.client.currency or "USD")
    run.bundle.deck_path = res.pptx_path
    run.ctx.store.write_artifact("11_render_report", {"pptx": str(res.pptx_path), "pdf": str(res.pdf_path) if res.pdf_path else None,
                                                      "thumbs": [str(p) for p in res.thumb_paths], "issues": res.issues})
    for issue in res.issues[:10]:
        run.ctx.warn(STAGE.agent, STAGE.id, issue)
