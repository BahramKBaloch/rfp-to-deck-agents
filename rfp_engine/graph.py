"""The LangGraph: one node per stage (node name = stage id), wired in order, plus the QA loop.

  01_intake → 02_constraints → 03_issue_tree → 04_evidence → 05_value_model → 06_realism → 07_storyline → 08_solution
  → 09_ghost_deck → 10_slides → 11_render → 12_checks → 13_critique → 14_gate ─(pass | force_exit)→ 16_finalize → END
                                                                            └─(revise)→ 15_respond → 05_value_model | 10_slides | 12_checks

The stage logic lives in each stage folder (``agent_*/stage_NN_*/stage.py``); the wrapper that adds events,
tracing and revision reuse around it lives in ``runner.py``. This file only says which stage runs after which.
"""

from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from rfp_engine.registry import IMPL_BY_ID, STAGES
from rfp_engine.runner import GraphState, stage_node


# ---- routing functions: read the small control-flow state and name the next edge
def _after_gate(state: GraphState) -> str:
    """After the gate: rework if it said 'revise'; otherwise (pass or round cap reached) finish."""
    return "revise" if state.get("decision") == "revise" else "done"


def _after_respond(state: GraphState) -> str:
    """After the authors respond: 15_respond picked the route (numbers, slides, or rebuttals only)."""
    return state.get("route", "rebuttals_only")


def _after_solution(state: GraphState) -> str:
    """In a rework round the ghost deck is kept and only the slides are rewritten."""
    return "loop" if state.get("round", 0) > 0 else "first"


def build_graph():
    """Compile the LangGraph StateGraph for one run."""
    g = StateGraph(GraphState)
    for s in STAGES:
        g.add_node(s.id, stage_node(s, IMPL_BY_ID[s.id]))

    # Agent 1 · Research & Analysis: a straight line
    g.add_edge(START, "01_intake")
    for a, b in [("01_intake", "02_constraints"), ("02_constraints", "03_issue_tree"), ("03_issue_tree", "04_evidence"),
                 ("04_evidence", "05_value_model"), ("05_value_model", "06_realism")]:
        g.add_edge(a, b)

    # Agent 2 · Strategy & Storyboarding. 06_realism is only re-entered when QA reworks the numbers, so the storyline
    # (whose governing thought becomes the cover headline) is always rebuilt from the current business case.
    g.add_edge("06_realism", "07_storyline")
    g.add_edge("07_storyline", "08_solution")
    g.add_conditional_edges("08_solution", _after_solution, {"first": "09_ghost_deck", "loop": "10_slides"})
    for a, b in [("09_ghost_deck", "10_slides"), ("10_slides", "11_render"), ("11_render", "12_checks")]:
        g.add_edge(a, b)

    # Agent 3 · Engagement Lead & QA: checks, critique, gate; 'revise' loops back through 15_respond
    g.add_edge("12_checks", "13_critique")
    g.add_edge("13_critique", "14_gate")
    g.add_conditional_edges("14_gate", _after_gate, {"revise": "15_respond", "done": "16_finalize"})
    g.add_conditional_edges("15_respond", _after_respond,
                            {"rework_numbers": "05_value_model", "rework_slides": "10_slides", "rebuttals_only": "12_checks"})
    g.add_edge("16_finalize", END)
    return g.compile()
