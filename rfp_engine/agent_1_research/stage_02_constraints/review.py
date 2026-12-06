"""LLM review of the client's constraints: conflicts between them, ambiguities and the assumptions we will make.

Code then cleans the result: conflict ids must resolve to known K-/C-/S-/R- ids, and every constraint the intake
already marked ambiguous is guaranteed to appear in the ambiguity list.
"""

from __future__ import annotations

from rfp_engine.agent_1_research.stage_01_intake.schema import RFPExtraction
from rfp_engine.core.context import RunContext

from .schema import ConflictDraft, ConstraintReview

STAGE = "02_constraints"
AGENT = "research"


def _known_ids(ex: RFPExtraction) -> set[str]:
    return ({k.id for k in ex.kpis} | {c.id for c in ex.constraints} | {s.id for s in ex.scope_areas}
            | {r.id for r in ex.requirements})


def clean_review(review: ConstraintReview, ex: RFPExtraction) -> tuple[ConstraintReview, list[str]]:
    """Drop unknown ids from conflicts and add intake-flagged ambiguities the LLM missed.

    Returns the cleaned review and a list of notes about what was changed.
    """
    known = _known_ids(ex)
    notes: list[str] = []
    conflicts: list[ConflictDraft] = []
    for c in review.conflicts:
        ids = [i for i in dict.fromkeys(c.constraint_ids) if i in known]
        dropped = [i for i in c.constraint_ids if i not in known]
        if dropped:
            notes.append(f"dropped unknown ids {dropped} from conflict '{c.description[:60]}'")
        conflicts.append(ConflictDraft(constraint_ids=ids, description=c.description))
    ambiguities = list(review.ambiguities)
    for con in ex.constraints:
        if con.is_ambiguous and not any(con.id in a for a in ambiguities):
            ambiguities.append(f"{con.id}: {con.ambiguity_note or con.text}")
            notes.append(f"added intake-flagged ambiguity {con.id}")
    cleaned = ConstraintReview(conflicts=conflicts, ambiguities=ambiguities,
                               assumptions_we_will_make=list(review.assumptions_we_will_make))
    return cleaned, notes


def review_constraints(ctx: RunContext, ex: RFPExtraction) -> ConstraintReview:
    """Flag conflicting and ambiguous constraints/targets; writes artifact '02_constraint_review'."""
    ctx.say(AGENT, STAGE, f"Reviewing {len(ex.constraints)} constraints against {len(ex.kpis)} targets for conflicts and ambiguity")
    raw = ctx.llm.structured("intake", "02_constraints", ConstraintReview, stage=STAGE, variables={
        "client": ex.client, "constraints": ex.constraints, "kpis": ex.kpis, "scope_areas": ex.scope_areas,
        "deliverable": ex.deliverable, "open_questions": ex.open_questions,
    })
    review, notes = clean_review(raw, ex)
    for note in notes:
        ctx.warn(AGENT, STAGE, f"Constraint review cleanup: {note}")
    ctx.store.write_artifact("02_constraint_review", review)
    ctx.say(AGENT, STAGE, f"Flagged {len(review.conflicts)} conflicts and {len(review.ambiguities)} ambiguities; "
                          f"{len(review.assumptions_we_will_make)} working assumptions to confirm with the client",
            conflicts=len(review.conflicts), ambiguities=len(review.ambiguities))
    return review
