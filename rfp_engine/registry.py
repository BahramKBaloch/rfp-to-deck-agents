"""The stage registry: the ordered list of the 16 stages, grouped by the agent that owns them.

This list is the single source of truth for stage order, numbering and agent ownership. It drives:
  1. the LangGraph nodes (graph.py builds one node per stage, named by the stage id),
  2. revision runs (runner.py reuses a stage from the parent run when the hash of everything it reads is unchanged),
  3. the generated diagrams and stage tables (diagram.py).
Each stage's contract (``STAGE``) and logic (``run``) live in its own folder: ``agent_*/stage_NN_*/stage.py``.
"""

from __future__ import annotations

from collections.abc import Callable
from types import ModuleType
from typing import Any

from rfp_engine.agent_1_research.stage_01_intake import stage as s01
from rfp_engine.agent_1_research.stage_02_constraints import stage as s02
from rfp_engine.agent_1_research.stage_03_issue_tree import stage as s03
from rfp_engine.agent_1_research.stage_04_evidence import stage as s04
from rfp_engine.agent_1_research.stage_05_value_model import stage as s05
from rfp_engine.agent_1_research.stage_06_realism import stage as s06
from rfp_engine.agent_2_strategy.stage_07_storyline import stage as s07
from rfp_engine.agent_2_strategy.stage_08_solution import stage as s08
from rfp_engine.agent_2_strategy.stage_09_ghost_deck import stage as s09
from rfp_engine.agent_2_strategy.stage_10_slides import stage as s10
from rfp_engine.agent_2_strategy.stage_11_render import stage as s11
from rfp_engine.agent_3_qa.stage_12_checks import stage as s12
from rfp_engine.agent_3_qa.stage_13_critique import stage as s13
from rfp_engine.agent_3_qa.stage_14_gate import stage as s14
from rfp_engine.agent_3_qa.stage_15_respond import stage as s15
from rfp_engine.agent_3_qa.stage_16_finalize import stage as s16
from rfp_engine.core.stage import Stage

AGENTS = {
    "research": "Agent 1 · Research & Analysis",
    "strategy": "Agent 2 · Strategy & Storyboarding",
    "qa": "Agent 3 · Engagement Lead & QA",
}

STAGE_MODULES: list[ModuleType] = [
    # Agent 1 · Research & Analysis
    s01, s02, s03, s04, s05, s06,
    # Agent 2 · Strategy & Storyboarding
    s07, s08, s09, s10, s11,
    # Agent 3 · Engagement Lead & QA
    s12, s13, s14, s15, s16,
]

STAGES: list[Stage] = [m.STAGE for m in STAGE_MODULES]
STAGE_BY_ID: dict[str, Stage] = {s.id: s for s in STAGES}
IMPL_BY_ID: dict[str, Callable[..., Any]] = {m.STAGE.id: m.run for m in STAGE_MODULES}


def downstream_of(changed: set[str]) -> list[str]:
    """Stages that (transitively) read any of the changed artifacts - used for revision impact analysis."""
    dirty_artifacts = set(changed)
    impacted: list[str] = []
    for s in STAGES:
        roots = {r.split(".")[0] for r in s.reads}
        if "*" in roots or roots & dirty_artifacts:
            impacted.append(s.id)
            dirty_artifacts |= set(s.writes) | set(s.rewrites)
    return impacted


def stage_label(stage: str, step: str = "") -> str:
    """Display name for an event or LLM-call stage: "05_value_model" + "levers" -> "05 Value model · levers".

    Names that are not stage ids (e.g. "run" for run-level events) are returned unchanged.
    """
    s = STAGE_BY_ID.get(stage)
    label = s.label if s else stage
    return f"{label} · {step}" if step else label
