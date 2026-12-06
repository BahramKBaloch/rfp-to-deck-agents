"""LLM writes the storyline (situation, complication, question, answer and key lines); code checks the claim ids."""

from __future__ import annotations

from rfp_engine.core.briefs import bundle_briefs
from rfp_engine.core.context import ArtifactBundle, RunContext
from rfp_engine.core.llm.structured import structured_checked

from .schema import Storyline

STAGE = "07_storyline"


def validate_storyline(s: Storyline, claim_ids: set[str]) -> list[str]:
    """3-5 key lines, each citing at least one known claim."""
    errors: list[str] = []
    if not 3 <= len(s.key_lines) <= 5:
        errors.append(f"key_lines: {len(s.key_lines)} given, need 3-5")
    for i, k in enumerate(s.key_lines):
        bad = [c for c in k.claim_ids if c not in claim_ids]
        if bad:
            errors.append(f"key line {i}: unknown claim ids {bad}")
        if not [c for c in k.claim_ids if c in claim_ids]:
            errors.append(f"key line {i}: cite at least one claim id from the register")
    return errors


def build_storyline(ctx: RunContext, bundle: ArtifactBundle) -> Storyline:
    """Write the storyline (role 'strategy'); writes artifact '07_storyline'."""
    claim_ids = {c.id for c in bundle.claims}
    ctx.say("strategy", STAGE, "Drafting the storyline (SCQA and governing thought)")
    story, _ = structured_checked(ctx, "strategy", "strategy", "07_storyline", Storyline, stage=STAGE,
                                  variables=bundle_briefs(bundle), validate=lambda s: validate_storyline(s, claim_ids))
    key_lines = [k.model_copy(update={"claim_ids": [c for c in k.claim_ids if c in claim_ids]}) for k in story.key_lines]
    story = story.model_copy(update={"key_lines": key_lines})
    ctx.store.write_artifact("07_storyline", story)
    ctx.say("strategy", STAGE, f"Governing thought: {story.governing_thought}")
    return story
