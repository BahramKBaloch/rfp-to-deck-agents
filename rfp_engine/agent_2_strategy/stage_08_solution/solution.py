"""LLM designs the solution plan (initiatives per scope area, quick wins, risks); code checks it."""

from __future__ import annotations

from rfp_engine.agent_1_research.stage_01_intake.schema import RFPExtraction
from rfp_engine.agent_3_qa.stage_14_gate.schema import Objection
from rfp_engine.core.briefs import bundle_briefs, objections_brief, revising_message, solution_brief
from rfp_engine.core.context import ArtifactBundle, RunContext
from rfp_engine.core.llm.structured import structured_checked

from .schema import SolutionArea, SolutionPlan

STAGE = "08_solution"
DEFAULT_QUICK_WIN_MONTHS = 6
MAX_TOKENS = 32000  # a full plan is long; avoids a wasted truncated call


def ttv_months(ex: RFPExtraction) -> int | None:
    """The tightest time-to-value constraint in months, if any."""
    months = [c.months for c in ex.constraints if c.kind == "time_to_value" and c.months]
    return min(months) if months else None


def validate_solution(plan: SolutionPlan, bundle: ArtifactBundle) -> list[str]:
    """Coverage of scope areas and levers, valid ids, quick wins inside the time-to-value window."""
    ex = bundle.extraction
    errors: list[str] = []
    scope_ids = {s.id for s in ex.scope_areas}
    req_ids = {r.id for r in ex.requirements}
    lever_ids = {lv.id for lv in bundle.value_model.levers} if bundle.value_model else set()
    covered = {a.scope_area_id for a in plan.areas}
    allowed = scope_ids or {""}  # an RFP without scope areas gets one solution area with scope_area_id ""
    errors += [f"scope area {s} has no solution area" for s in sorted(scope_ids - covered)]
    errors += [f"unknown scope area {s!r} (allowed: {sorted(allowed)})" for s in sorted(covered - allowed)]
    if not plan.areas:
        errors.append("no solution areas")
    inits = [i for a in plan.areas for i in a.initiatives]
    init_ids = [i.id for i in inits]
    if len(set(init_ids)) != len(init_ids):
        errors.append("initiative ids must be unique across all areas")
    for a in plan.areas:
        for i in a.initiatives:
            if not i.requirement_ids or any(r not in req_ids for r in i.requirement_ids):
                errors.append(f"{i.id}: requirement_ids must be non-empty and valid (got {i.requirement_ids})")
            errors += [f"{i.id}: unknown lever id {lv}" for lv in i.lever_ids if lv not in lever_ids]
            errors += [f"{i.id}: unknown dependency {d}" for d in i.dependencies if d not in init_ids]
            if i.scope_area_id != a.scope_area_id:
                errors.append(f"{i.id}: scope_area_id {i.scope_area_id} differs from its area {a.scope_area_id}")
            if not 1 <= i.start_month <= i.end_month:
                errors.append(f"{i.id}: need 1 <= start_month <= end_month")
    used = {lv for i in inits for lv in i.lever_ids}
    errors += [f"lever {lv} is not delivered by any initiative" for lv in sorted(lever_ids - used)]
    window = ttv_months(ex) or DEFAULT_QUICK_WIN_MONTHS
    quick = [i for i in inits if i.phase == "quick_win"]
    if not quick:
        errors.append(f"no quick_win initiative; add at least one that shows measurable benefit by month {window}")
    errors += [f"{i.id}: quick_win must end by month {window} (ends M{i.end_month}); make it foundation/scale or shorten it"
               for i in quick if i.end_month > window]
    if len(plan.risks) < 4:
        errors.append(f"only {len(plan.risks)} risks; give 4-10 material risks")
    return errors


def _renumber(plan: SolutionPlan) -> SolutionPlan:
    """Stable ids IN-01.. (dependencies remapped) and RK-01.."""
    mapping: dict[str, str] = {}
    n = 0
    for a in plan.areas:
        for i in a.initiatives:
            n += 1
            mapping.setdefault(i.id, f"IN-{n:02d}")
    areas = []
    for a in plan.areas:
        inits = [i.model_copy(update={"id": mapping[i.id], "dependencies": [mapping[d] for d in i.dependencies if d in mapping]})
                 for i in a.initiatives]
        areas.append(a.model_copy(update={"initiatives": inits}))
    risks = [r.model_copy(update={"id": f"RK-{k:02d}"}) for k, r in enumerate(plan.risks, start=1)]
    return plan.model_copy(update={"areas": areas, "risks": risks})


def _drop_unknown_ids(plan: SolutionPlan, bundle: ArtifactBundle) -> SolutionPlan:
    """Keep only requirement and lever ids that exist (unknown ones would fail id resolution downstream)."""
    req_ids = {r.id for r in bundle.extraction.requirements}
    lever_ids = {lv.id for lv in bundle.value_model.levers} if bundle.value_model else set()
    areas = [a.model_copy(update={"initiatives": [
        i.model_copy(update={"requirement_ids": [r for r in i.requirement_ids if r in req_ids],
                             "lever_ids": [lv for lv in i.lever_ids if lv in lever_ids]})
        for i in a.initiatives]}) for a in plan.areas]
    return plan.model_copy(update={"areas": areas})


def _ensure_exclusions(plan: SolutionPlan, ex: RFPExtraction) -> SolutionPlan:
    """Every excluded solution from the RFP appears in an out_of_scope list (added to the first area if missing)."""
    if not plan.areas:
        return plan
    listed = " ".join(o.lower() for a in plan.areas for o in a.out_of_scope)
    missing = [c for c in ex.constraints if c.kind == "excluded_solution" and (c.solution or c.text).lower() not in listed]
    if not missing:
        return plan
    first: SolutionArea = plan.areas[0]
    extra = [f"{c.solution or c.text} - excluded by the client ({c.id})" for c in missing]
    areas = [first.model_copy(update={"out_of_scope": [*first.out_of_scope, *extra]}), *plan.areas[1:]]
    return plan.model_copy(update={"areas": areas})


def build_solution(ctx: RunContext, bundle: ArtifactBundle, feedback: list[Objection] | None = None,
                   previous: SolutionPlan | None = None) -> SolutionPlan:
    """Design initiatives per scope area mapped to requirements and levers (role 'strategy'); writes artifact '08_solution'.

    With ``feedback`` the previous plan is revised rather than rebuilt: ``previous`` if given (a parent run's plan in a
    revision run), else ``bundle.solution``.
    """
    ex = bundle.extraction
    previous = previous if previous is not None else bundle.solution
    window = ttv_months(ex)
    ctx.say("strategy", STAGE, revising_message("the solution", feedback) if feedback else
            f"Designing initiatives for {len(ex.scope_areas)} scope areas")
    variables = {**bundle_briefs(bundle), "ttv_window": window or DEFAULT_QUICK_WIN_MONTHS, "ttv_stated": window is not None,
                 "has_feedback": bool(feedback), "feedback": objections_brief(feedback or []),
                 "previous_solution": solution_brief(previous) if feedback else ""}
    plan, _ = structured_checked(ctx, "strategy", "strategy", "08_solution", SolutionPlan, stage=STAGE, variables=variables,
                                 validate=lambda p: validate_solution(p, bundle), max_tokens=MAX_TOKENS)
    plan = _ensure_exclusions(_drop_unknown_ids(_renumber(plan), bundle), ex)
    ctx.store.write_artifact("08_solution", plan)
    n = sum(len(a.initiatives) for a in plan.areas)
    q = sum(1 for a in plan.areas for i in a.initiatives if i.phase == "quick_win")
    ctx.say("strategy", STAGE, f"Solution: {n} initiatives ({q} quick wins), {len(plan.risks)} risks")
    return plan
