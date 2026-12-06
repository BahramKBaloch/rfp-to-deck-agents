"""Stage 03 schemas: the issue tree, root-cause hypotheses and research questions."""

from __future__ import annotations

from typing import Literal

from rfp_engine.core.schemas.common import Strict

# ---- Output (handed to other stages) ----
# IssueTree is both the LLM reply and the persisted artifact.


class IssueNode(Strict):
    id: str  # I-01
    parent_id: str  # "" for roots
    kpi_ids: list[str]
    question: str  # the issue, phrased as a question
    hypothesis: str


class RootCause(Strict):
    id: str  # RC-01
    kpi_ids: list[str]
    issue_id: str
    hypothesis: str
    mechanism: str  # how it drives the KPI
    diagnostic_test: str  # what data would confirm/refute it
    status: Literal["supported", "hypothesis", "data_gap"]


class ResearchQuestion(Strict):
    id: str  # Q-01
    question: str
    metric: str  # what we want a benchmark for
    segment: str  # industry / sub-segment
    geography: str
    kpi_ids: list[str]
    search_queries: list[str]  # 1-3 web queries


class IssueTree(Strict):
    governing_question: str
    kpi_driver_notes: list[str]  # how KPIs relate to each other (e.g. availability -> lost sales -> revenue)
    nodes: list[IssueNode]
    root_causes: list[RootCause]
    research_questions: list[ResearchQuestion]
