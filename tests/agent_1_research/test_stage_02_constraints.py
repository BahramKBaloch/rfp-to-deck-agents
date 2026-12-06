"""Stage 02 Constraints: the constraint review clean-up."""

from __future__ import annotations

from intake_builders import extraction, kpi

from rfp_engine.agent_1_research.stage_01_intake.schema import Constraint

# --------------------------------------------------------------------------- constraint review clean-up


def test_clean_review_drops_unknown_ids_and_adds_flagged_ambiguities() -> None:
    from rfp_engine.agent_1_research.stage_02_constraints.review import clean_review
    from rfp_engine.agent_1_research.stage_02_constraints.schema import ConflictDraft, ConstraintReview

    ex = extraction([kpi("K-01", "Cost", 10, 8, "q")])
    ex.constraints = [Constraint(id="C-01", kind="budget_cap", text="keep costs reasonable", amount=None, currency="",
                                 period_months=None, months=None, solution="", metric="", threshold=None, rule="",
                                 is_ambiguous=True, ambiguity_note="no amount given", source_quote="")]
    raw = ConstraintReview(conflicts=[ConflictDraft(constraint_ids=["C-01", "K-01", "C-99"], description="tension")],
                           ambiguities=[], assumptions_we_will_make=[])
    review, notes = clean_review(raw, ex)
    assert review.conflicts[0].constraint_ids == ["C-01", "K-01"]
    assert review.ambiguities == ["C-01: no amount given"] and len(notes) == 2
