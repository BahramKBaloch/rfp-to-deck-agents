"""Stage 02 schemas: conflicts and ambiguities found in the client's constraints."""

from __future__ import annotations

from rfp_engine.core.schemas.common import Strict

# ---- Output (handed to other stages) ----
# ConstraintReview is both the LLM reply and the persisted 02_constraint_review artifact; ConflictDraft is one of its fields.


class ConflictDraft(Strict):
    constraint_ids: list[str]
    description: str


class ConstraintReview(Strict):
    """LLM pass over the compiled constraints: conflicts and ambiguities to flag, never silently resolve."""

    conflicts: list[ConflictDraft]
    ambiguities: list[str]
    assumptions_we_will_make: list[str]
