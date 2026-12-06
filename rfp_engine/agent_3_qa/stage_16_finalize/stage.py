"""Stage 16 · Finalize — Agent 3 · Engagement Lead & QA

What it does: Builds the traceability matrix (requirement -> lever / initiative -> claim -> evidence -> slide) and the CSV
exports. If the QA loop stopped with open issues, adds an 'Open issues' slide (open_issues.py) and re-renders.
Why:     Traceability (requirement -> claim -> evidence -> slide), CSV exports, and an "Open issues" slide when the gate
         did not pass - problems are disclosed, never shipped silently.
Reads:   all artifacts
Writes:  16_traceability, exports/; exports/ gets traceability.csv and evidence_register.csv. If the QA loop stopped
         with open issues it also rewrites 10_deck_spec, 14_objections and the deck; a revision run also adds the slide
         changes to 01_revision_diff (not in the contract, like its creation in 01_intake)
Kind:    code — no LLM
Prompt:  none
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rfp_engine.agent_2_strategy.stage_10_slides.schema import DeckSpec
from rfp_engine.core.stage import Stage

if TYPE_CHECKING:
    from rfp_engine.runner import GraphState, Run


STAGE = Stage(
    id="16_finalize", number=16, agent="qa", title="Finalize", kind="code",
    reads=("*",),
    writes=("16_traceability", "exports/"),
    rewrites=("10_deck_spec", "14_objections"),
    cacheable=False,
)


def run(run: Run, state: GraphState) -> None:
    """Open-issues slide (if QA stopped at the round cap), traceability matrix, CSV exports and the revision summary."""
    from rfp_engine.agent_3_qa.stage_16_finalize.traceability import build_traceability, evidence_register_csv, to_csv

    b, store = run.bundle, run.ctx.store
    open_left = [o for o in run.ledger if o.status in ("open", "rebuttal_rejected") and o.severity in ("blocker", "major")]
    if state.get("decision") == "force_exit" and open_left and b.deck:
        from rfp_engine.agent_3_qa.stage_16_finalize.open_issues import open_issues_slide

        for o in open_left:
            o.status = "carried_to_open_issues"
        b.deck.slides.append(open_issues_slide(open_left, order=len(b.deck.slides) + 1))
        store.write_artifact("10_deck_spec", b.deck)
        store.write_artifact("14_objections", run.ledger)
        from rfp_engine.agent_2_strategy.stage_11_render.renderer import render_deck

        res = render_deck(b.deck, store.deck_dir, currency=b.extraction.client.currency or "USD")
        b.deck_path = res.pptx_path
        run.ctx.say("qa", STAGE.id, f"Iteration cap reached: {len(open_left)} unresolved objections moved to an 'Open issues' slide")
    matrix = build_traceability(b)
    store.write_artifact("16_traceability", matrix)
    to_csv(matrix, store.exports / "traceability.csv")
    evidence_register_csv(b.sources, b.evidence, store.exports / "evidence_register.csv")
    if run.parent:
        from rfp_engine.revision.diff import slide_changes

        diff = store.read_artifact("01_revision_diff") or {}
        diff["reused_stages"] = list(run.manifest.reused_stages)
        diff["impacted_stages"] = list(run.manifest.recomputed_stages)
        parent_deck = run.parent.read_artifact("10_deck_spec")
        diff["slide_changes"] = slide_changes(DeckSpec.model_validate(parent_deck) if parent_deck else None, b.deck)
        store.write_artifact("01_revision_diff", diff)
    cov = sum(1 for r in matrix.rows if r.coverage == "covered")
    run.ctx.say("qa", STAGE.id, f"Traceability: {cov}/{len(matrix.rows)} requirements covered · {len(matrix.unbound_numbers)} unbound numbers")
    run.ctx.tracer.score("requirements_covered_pct", 100.0 * cov / max(1, len(matrix.rows)))
