"""Stage 03 Issue tree: the validator flags KPIs no issue covers and wrong research-question counts."""

from __future__ import annotations

import handmade_bundle as hb

from rfp_engine.agent_1_research.stage_03_issue_tree.issue_tree import validate_issue_tree


def test_issue_tree_validator_flags_uncovered_kpis_and_question_counts():
    b = hb.horizon_bundle()
    errors = validate_issue_tree(b.issue_tree, b.extraction, 10)
    assert not any(e.startswith("KPI ") for e in errors)  # fixture covers all KPIs
    assert any("research_questions: 1 given" in e for e in errors)
    tree = b.issue_tree.model_copy(update={"nodes": b.issue_tree.nodes[:1]})
    errors = validate_issue_tree(tree, b.extraction, 10)
    assert any(e.startswith("KPI K-03") for e in errors)
    assert any("RC-02: issue_id I-02" in e for e in errors)
