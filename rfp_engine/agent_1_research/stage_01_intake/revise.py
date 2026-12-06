"""Revision intake: apply the client's change request to the parent run's extraction as a small patch.

Why not re-extract the whole RFP? A fresh extraction rewords and renumbers items at random, so a one-line change
request would look like many added/removed requirements and every later stage would see "changed" input.
Patching keeps every untouched item identical, so the requirement diff shows only the real change.

Flow: LLM turns the change request into an ExtractionPatch (prompt_revise.md) -> code applies it by id ->
the normal quote check, magnitude fix and KPI arithmetic run on the result (in extract.py); the arithmetic
check also gets the parent's version of each patched KPI (patched_kpis) so values the change left alone are not
reported as missing from the change-request quote.
"""

from __future__ import annotations

from rfp_engine.core.context import RunContext

from .schema import ExtractionPatch, KPITarget, RFPExtraction

STAGE = "01_intake"
AGENT = "research"


def _next_id(prefix: str, items: list) -> str:
    nums = [int(i.id.split("-")[1]) for i in items if i.id.startswith(f"{prefix}-") and i.id.split("-")[1].isdigit()]
    return f"{prefix}-{max(nums, default=0) + 1:02d}"


def _upsert(items: list, edits: list, prefix: str) -> None:
    """Edits whose id is in ``items`` replace that item (in place); any other edit is appended with the next id."""
    by_id = {it.id: n for n, it in enumerate(items)}
    for new in edits:
        if new.id in by_id:
            items[by_id[new.id]] = new
        else:
            new.id = _next_id(prefix, items)
            items.append(new)


def apply_patch(parent: RFPExtraction, patch: ExtractionPatch) -> tuple[RFPExtraction, list[str]]:
    """The parent extraction with the patch applied (ids kept stable). Returns (extraction, notes)."""
    ex = parent.model_copy(deep=True)
    _upsert(ex.kpis, patch.kpis, "K")
    _upsert(ex.constraints, patch.constraints, "C")
    _upsert(ex.requirements, patch.requirements, "R")
    removed = set(patch.removed_ids)
    known = {i.id for i in ex.kpis + ex.constraints + ex.requirements}
    notes = [f"removed id {i} not in the brief - ignored" for i in sorted(removed - known)]
    ex.kpis = [k for k in ex.kpis if k.id not in removed]
    ex.constraints = [c for c in ex.constraints if c.id not in removed]
    ex.requirements = [r for r in ex.requirements if r.id not in removed]
    if patch.deliverable_changed:
        ex.deliverable = patch.deliverable_changed[0].to_spec()
    ex.open_questions = list(ex.open_questions) + [q for q in patch.open_questions_added if q not in ex.open_questions]
    return ex, notes


def patched_kpis(parent: RFPExtraction, revised: RFPExtraction) -> dict[str, KPITarget]:
    """The parent's version of every KPI the patch changed, by id.

    The KPI arithmetic check uses it: a changed KPI is quoted from the change request, which often states only
    the new figures, so a value the patch left unchanged (typically the baseline) is checked against the parent's
    quote instead of being flagged as missing from the new one."""
    before = {k.id: k for k in parent.kpis}
    return {k.id: before[k.id] for k in revised.kpis if k.id in before and k != before[k.id]}


def revise_extraction(ctx: RunContext, parent: RFPExtraction) -> RFPExtraction:
    """Ask the LLM for the change request's edits and apply them to the parent extraction."""
    ctx.say(AGENT, STAGE, "Revision: applying the client's change request to the previous brief (unchanged items stay identical)")
    patch = ctx.llm.structured("intake", "01_intake.revise", ExtractionPatch, stage=STAGE, call_name="01_intake:revise",
                               variables={"kpis": parent.kpis, "constraints": parent.constraints,
                                          "requirements": parent.requirements, "deliverable": parent.deliverable,
                                          "change_request": ctx.config.change_request or ""})
    ex, notes = apply_patch(parent, patch)
    ctx.say(AGENT, STAGE, f"Change request: {patch.summary}")
    for n in notes:
        ctx.warn(AGENT, STAGE, f"Revision patch: {n}")
    return ex
