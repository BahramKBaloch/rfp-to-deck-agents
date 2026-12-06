"""RunContext (passed to every stage) and ArtifactBundle (everything QA / traceability needs)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rfp_engine.agent_1_research.stage_01_intake.schema import RFPExtraction
from rfp_engine.agent_1_research.stage_02_constraints.schema import ConstraintReview
from rfp_engine.agent_1_research.stage_03_issue_tree.schema import IssueTree
from rfp_engine.agent_1_research.stage_04_evidence.schema import EvidenceItem, SourceCandidate
from rfp_engine.agent_1_research.stage_05_value_model.schema import BusinessCase, ValueModelDraft
from rfp_engine.agent_1_research.stage_06_realism.schema import Claim, TargetRealism
from rfp_engine.agent_2_strategy.stage_07_storyline.schema import Storyline
from rfp_engine.agent_2_strategy.stage_08_solution.schema import SolutionPlan
from rfp_engine.agent_2_strategy.stage_09_ghost_deck.schema import GhostDeck
from rfp_engine.agent_2_strategy.stage_10_slides.schema import DeckSpec
from rfp_engine.agent_3_qa.stage_14_gate.schema import Objection
from rfp_engine.core.llm.client import LLMClient
from rfp_engine.core.schemas.run import RunConfig

from .runstore import RunStore
from .tracing import Tracer


@dataclass
class RunContext:
    store: RunStore
    llm: LLMClient
    tracer: Tracer
    config: RunConfig
    rfp_text: str = ""

    def say(self, agent: str, stage: str, message: str, *, step: str = "", **data: Any) -> None:
        """Human-readable narration shown in the UI's live feed. ``stage`` is a stage id; ``step`` an optional sub-step."""
        self.store.emit("agent_message", agent, stage, message, **({"step": step} if step else {}), **data)

    def warn(self, agent: str, stage: str, message: str, *, step: str = "", **data: Any) -> None:
        """A warning in the live feed (the run continues)."""
        self.store.emit("warning", agent, stage, message, **({"step": step} if step else {}), **data)


@dataclass
class ArtifactBundle:
    """Every artifact of a run, as typed objects. Built by the pipeline; consumed by QA, traceability, UI."""

    rfp_text: str
    extraction: RFPExtraction
    constraint_review: ConstraintReview | None = None
    issue_tree: IssueTree | None = None
    sources: list[SourceCandidate] = field(default_factory=list)
    evidence: list[EvidenceItem] = field(default_factory=list)
    claims: list[Claim] = field(default_factory=list)
    value_model: ValueModelDraft | None = None
    business_case: BusinessCase | None = None
    realism: list[TargetRealism] = field(default_factory=list)
    consistency_findings: list[str] = field(default_factory=list)
    storyline: Storyline | None = None
    solution: SolutionPlan | None = None
    ghost_deck: GhostDeck | None = None
    deck: DeckSpec | None = None
    deck_path: Path | None = None
    objections: list[Objection] = field(default_factory=list)
    data_gaps: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)

    # ---- id lookups used by checks
    def ids(self) -> dict[str, str]:
        """Map every known artifact id -> its kind."""
        out: dict[str, str] = {}
        ex = self.extraction
        for r in ex.requirements:
            out[r.id] = "requirement"
        for k in ex.kpis:
            out[k.id] = "kpi"
        for c in ex.constraints:
            out[c.id] = "constraint"
        for s in ex.scope_areas:
            out[s.id] = "scope_area"
        for e in self.evidence:
            out[e.id] = "evidence"
        for c in self.claims:
            out[c.id] = "claim"
        if self.value_model:
            for lv in self.value_model.levers:
                out[lv.id] = "lever"
            for p in self.value_model.pools:
                out[p.id] = "pool"
            for c in self.value_model.costs:
                out[c.id] = "cost"
        if self.issue_tree:
            for n in self.issue_tree.nodes:
                out[n.id] = "issue"
            for rc in self.issue_tree.root_causes:
                out[rc.id] = "root_cause"
        if self.solution:
            for a in self.solution.areas:
                for i in a.initiatives:
                    out[i.id] = "initiative"
            for rk in self.solution.risks:
                out[rk.id] = "risk"
        if self.deck:
            for s in self.deck.slides:
                out[s.id] = "slide"
        return out
