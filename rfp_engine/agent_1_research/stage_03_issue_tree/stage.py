"""Stage 03 · Issue tree — Agent 1 · Research & Analysis

What it does: Builds the KPI driver tree, a MECE issue tree, root-cause hypotheses and the research questions that
drive the evidence search.
Why:     Frames the problem like consultants do: why each KPI is off target (root-cause hypotheses) and which research
         questions the evidence must answer.
Reads:   01_extraction (client, kpis, scope_areas), 02_constraint_review; a revision run also reads the parent run's
         research questions (kept verbatim where still relevant, so the frozen evidence pack covers them)
Writes:  03_issue_tree
Kind:    llm+code — LLM proposes; code validates (one repair round) and adds a placeholder branch for any KPI still
         uncovered
Prompt:  prompt.md
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rfp_engine.core.stage import Stage

if TYPE_CHECKING:
    from rfp_engine.runner import GraphState, Run


STAGE = Stage(
    id="03_issue_tree", number=3, agent="research", title="Issue tree", kind="llm+code",
    reads=("01_extraction.client", "01_extraction.kpis", "01_extraction.scope_areas", "02_constraint_review"),
    writes=("03_issue_tree",),
    prompts=("03_issue_tree",),
)


def run(run: Run, state: GraphState) -> None:
    """Build the issue tree and research questions (issue_tree.py writes the artifact)."""
    from rfp_engine.agent_1_research.stage_03_issue_tree.issue_tree import build_issue_tree

    prior = None
    if run.parent:  # revision: keep the parent's research questions where still relevant (their evidence is frozen)
        parent_tree = run.parent.read_artifact("03_issue_tree") or {}
        prior = [{k: q.get(k) for k in ("id", "question", "metric", "segment", "geography", "kpi_ids", "search_queries")}
                 for q in parent_tree.get("research_questions", [])]
    run.bundle.issue_tree = build_issue_tree(run.ctx, run.bundle.extraction, run.bundle.constraint_review, prior)
