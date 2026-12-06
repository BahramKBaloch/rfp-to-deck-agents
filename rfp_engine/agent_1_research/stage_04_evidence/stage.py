"""Stage 04 · Evidence — Agent 1 · Research & Analysis

What it does: Answers each research question with sources from the web: search, snapshot, screen, extract benchmark
figures and verify that each quote and number really is in the source. Every source considered is logged,
accepted or rejected (with reason codes).
Why:     Grounding: builds the Evidence Register of sources kept AND rejected (with reasons), verifies every quote in a
         saved snapshot, grades source quality T0-T4, and freezes the pack so runs are reproducible.
Reads:   03_issue_tree (research_questions), 01_extraction (kpis); a frozen evidence pack replaces the web search when one is given
Writes:  04_sources, 04_evidence, 04_evidence_pack; also exports/evidence_register.csv
Kind:    llm+code — web search and LLM screening, extraction and judging; code fetches, dedupes and checks every quote
         and number
Prompt:  prompt_search.md, prompt_screen.md, prompt_extract.md, prompt_judge.md
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rfp_engine.core.stage import Stage

if TYPE_CHECKING:
    from rfp_engine.runner import GraphState, Run


STAGE = Stage(
    id="04_evidence", number=4, agent="research", title="Evidence", kind="llm+code",
    reads=("03_issue_tree.research_questions", "01_extraction.kpis"),
    writes=("04_sources", "04_evidence", "04_evidence_pack"),
    prompts=("04_evidence.search", "04_evidence.screen", "04_evidence.extract", "04_evidence.judge"),
)


def run(run: Run, state: GraphState) -> None:
    """Run the evidence pipeline (pipeline.py writes the artifacts) and record the evidence pack id."""
    from rfp_engine.agent_1_research.stage_04_evidence.pipeline import build_evidence

    sources, evidence = build_evidence(run.ctx, run.bundle.extraction, run.bundle.issue_tree)
    run.bundle.sources, run.bundle.evidence = sources, evidence
    set_pack_id(run)


def set_pack_id(run: Run) -> None:
    """Copy the evidence pack id into the run manifest (also called when the stage is reused from a parent run)."""
    pack = run.ctx.store.read_artifact("04_evidence_pack")
    if isinstance(pack, dict) and pack.get("pack_id"):
        run.update_manifest(evidence_pack_id=pack["pack_id"])
