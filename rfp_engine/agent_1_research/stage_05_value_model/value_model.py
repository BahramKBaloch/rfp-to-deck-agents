"""LLM proposes the value pools, levers and cost lines; code checks every reference before the value engine runs.

The value engine (code) sizes everything; this stage only proposes the structure: which money pools
exist (anchored on client baselines or evidence), which levers act on them (overlapping levers share a
pool so the engine can sequence them without double counting) and what it costs.
"""

from __future__ import annotations

import math
import re

from rfp_engine.agent_1_research.stage_01_intake.schema import Constraint, RFPExtraction
from rfp_engine.agent_1_research.stage_03_issue_tree.schema import IssueTree
from rfp_engine.agent_1_research.stage_04_evidence.schema import EvidenceItem
from rfp_engine.agent_3_qa.stage_14_gate.schema import Objection
from rfp_engine.core.briefs import (
    evidence_brief,
    extraction_brief,
    issue_tree_brief,
    objections_brief,
    revising_message,
    value_model_brief,
)
from rfp_engine.core.context import RunContext
from rfp_engine.core.llm.structured import structured_checked

from .engine import cap_compared_costs, cap_scope
from .schema import CostLine, ValueLever, ValueModelDraft

STAGE = "05_value_model"
STEP = "levers"
SOURCE_PREFIXES = ("K-", "EV-", "ASSUMPTION:")
# a stated percentage or percentage range in free text: "20%", "0.6 %", "10-15%", "3 to 63 per cent"
_PCT = re.compile(r"(?<![\d.,])(\d+(?:\.\d+)?)(?:\s*(?:-|–|to)\s*(\d+(?:\.\d+)?))?\s*(?:%|per\s?cent\b)", re.IGNORECASE)
UNITS_HINT = ("impact_pct_of_pool is a PERCENT from 0 to 100 (20 means 20%, 0.6 means 0.6%), not a fraction "
              "(0.2 is 0.2%, not 20%)")


def binding_constraints(ex: RFPExtraction) -> str:
    """The constraints that shape a value model, stated as explicit modelling rules."""
    cur = ex.client.currency or "USD"
    lines = []
    for c in ex.constraints:
        if c.kind == "budget_cap" and c.amount is not None:
            period = f" over {c.period_months} months" if c.period_months else ""
            scope = cap_scope(c)
            if scope:
                lines.append(f"- {c.id} {scope}-only sub-cap {c.amount:,.0f} {c.currency or cur}{period}: write '{scope}' in the item "
                             f"or basis of every {scope} cost line; those lines together must fit.")
            else:
                lines.append(f"- {c.id} budget cap {c.amount:,.0f} {c.currency or cur}{period}: total of all cost lines incl. "
                             "contingency (incurred within the cap period) must fit.")
        elif c.kind == "time_to_value" and c.months is not None:
            lines.append(f"- {c.id} time to value {c.months} months: some levers must start early enough to show measurable benefit by then.")
        elif c.kind == "excluded_solution":
            lines.append(f"- {c.id} EXCLUDED: {c.solution or c.text} - no lever or cost line may depend on it.")
        elif c.kind == "must_not_degrade":
            lines.append(f"- {c.id} must not degrade: {c.metric or c.text} - use as guardrail metric where a lever could harm it.")
        elif c.kind in ("accounting_rule", "data_condition", "other"):
            lines.append(f"- {c.id} {c.kind}: {c.rule or c.text}")
    return "\n".join(lines) or "- none stated"


def validate_value_model(vm: ValueModelDraft, ex: RFPExtraction, tree: IssueTree, evidence: list[EvidenceItem]) -> list[str]:
    """Rule violations in a proposed value model (ids, pool anchoring, evidence, costs vs cap)."""
    errors: list[str] = []
    pool_ids = [p.id for p in vm.pools]
    pools = {p.id: p for p in vm.pools}
    known = {k.id for k in ex.kpis} | {e.id for e in evidence}
    if len(set(pool_ids)) != len(pool_ids):
        errors.append("pool ids must be unique")
    for p in vm.pools:
        if not p.source.startswith(SOURCE_PREFIXES):
            errors.append(f"{p.id}: source must be a K-id, an EV-id or 'ASSUMPTION:<text>', got '{p.source}'")
        elif not p.source.startswith("ASSUMPTION:") and p.source not in known:
            errors.append(f"{p.id}: source {p.source} is not a known KPI or evidence id")
        if p.baseline_annual <= 0:
            errors.append(f"{p.id}: baseline_annual must be positive")
        if p.kind == "revenue_margin" and not (p.margin_rate and 0 < p.margin_rate <= 1):
            errors.append(f"{p.id}: revenue_margin pools need margin_rate in (0, 1]")
    errors += _lever_errors(vm.levers, pools, ex, tree, evidence)
    errors += _unit_errors(vm.levers)
    errors += _cost_errors(vm, ex)
    return errors


def _stated_pcts(text: str) -> list[float]:
    """Every percentage stated in a free-text field (both ends of a range)."""
    return [float(n) for m in _PCT.finditer(text) for n in m.groups() if n is not None]


def _values(lv: ValueLever) -> list[float]:
    r = lv.impact_pct_of_pool
    return [v for v in (r.low, r.base, r.high) if v > 0]


def _states_own_value(lv: ValueLever) -> bool:
    """The rationale states one of the lever's own values as a percent ('0.6%' for 0.6): a genuine sub-1 percent."""
    stated = _stated_pcts(lv.rationale)
    return any(math.isclose(p, v, rel_tol=0.01) for v in _values(lv) for p in stated)


def _fraction_mismatch(lv: ValueLever) -> bool:
    """A sub-1 lever whose rationale states 100x one of its values ('base 20%' for 0.2) and never the value itself:
    the model wrote a fraction where a percent was meant."""
    if lv.pnl_effect == "non_financial" or not _values(lv) or lv.impact_pct_of_pool.high > 1:
        return False
    stated = _stated_pcts(lv.rationale)
    hits = any(math.isclose(p, 100 * v, rel_tol=0.01) for v in _values(lv) for p in stated)
    return hits and not _states_own_value(lv)


def _all_fractions(levers: list[ValueLever]) -> list[ValueLever]:
    """The money levers, when every one of them (at least two) lies within 0-1 and no rationale confirms a genuine
    sub-1 percent - the signature of a whole model written in fractions. Empty otherwise."""
    money = [lv for lv in levers if lv.pnl_effect != "non_financial" and lv.impact_pct_of_pool.high > 0]
    if len(money) < 2 or any(lv.impact_pct_of_pool.high > 1 for lv in money) or any(_states_own_value(lv) for lv in money):
        return []
    return money


def _unit_errors(levers: list[ValueLever]) -> list[str]:
    """impact_pct_of_pool written as fractions instead of percents (which would shrink the business case 100x)."""
    money = _all_fractions(levers)
    if money:
        return [(f"levers {[lv.id for lv in money]}: every impact_pct_of_pool is at most 1, which looks like fractions. "
                 f"{UNITS_HINT}. Rewrite them as percents; if a value really is below 1%, state that percent "
                 "(e.g. '0.6%') in its rationale")]
    return [(f"{lv.id}: impact_pct_of_pool {lv.impact_pct_of_pool.low:g}/{lv.impact_pct_of_pool.base:g}/"
             f"{lv.impact_pct_of_pool.high:g} but the rationale states 100x that as a percent. {UNITS_HINT}. "
             "Make the field and the rationale agree") for lv in levers if _fraction_mismatch(lv)]


def _lever_errors(levers: list[ValueLever], pools: dict, ex: RFPExtraction, tree: IssueTree, evidence: list[EvidenceItem]) -> list[str]:
    errors: list[str] = []
    scope_ids = {s.id for s in ex.scope_areas}
    req_ids = {r.id for r in ex.requirements}
    ev_ids = {e.id for e in evidence}
    rc_ids = {r.id for r in tree.root_causes}
    has_guard = any(c.kind == "must_not_degrade" for c in ex.constraints)
    if not levers:
        errors.append("no levers proposed")
    for lv in levers:
        unpooled = lv.pnl_effect == "non_financial" and not lv.pool_id  # carries no money, needs no pool
        if not unpooled and lv.pool_id not in pools:
            errors.append(f"{lv.id}: pool_id {lv.pool_id} does not exist in pools {sorted(pools)}")
        elif not unpooled and lv.pnl_effect != pools[lv.pool_id].kind:
            errors.append(f"{lv.id}: pnl_effect {lv.pnl_effect} differs from its pool kind {pools[lv.pool_id].kind}")
        if lv.scope_area_id not in scope_ids and (scope_ids or lv.scope_area_id):
            hint = "" if scope_ids else ' (the RFP names no scope areas: use "")'
            errors.append(f"{lv.id}: unknown scope_area_id {lv.scope_area_id}{hint}")
        if not lv.requirement_ids or any(r not in req_ids for r in lv.requirement_ids):
            errors.append(f"{lv.id}: requirement_ids must be non-empty and valid (got {lv.requirement_ids})")
        bad_ev = [e for e in lv.evidence_ids if e not in ev_ids]
        if bad_ev:
            errors.append(f"{lv.id}: unknown evidence ids {bad_ev} - cite only ids from the evidence register")
        if not lv.is_assumption and not [e for e in lv.evidence_ids if e in ev_ids]:
            errors.append(f"{lv.id}: cites no evidence, so is_assumption must be true")
        if not 0 <= lv.impact_pct_of_pool.low <= lv.impact_pct_of_pool.high <= 100:
            errors.append(f"{lv.id}: impact_pct_of_pool must lie within 0-100")
        if lv.start_month < 1 or lv.months_to_full < 1:
            errors.append(f"{lv.id}: start_month and months_to_full must be >= 1")
        bad_rc = [r for r in lv.root_cause_ids if r not in rc_ids]
        if bad_rc:
            errors.append(f"{lv.id}: unknown root cause ids {bad_rc}")
        if has_guard and not lv.guardrail_metric.strip():
            errors.append(f"{lv.id}: guardrail_metric is empty although the RFP has must-not-degrade constraints")
    return errors


def _capped_lines(costs: list[CostLine], cap: Constraint) -> list[CostLine]:
    """Cost lines a cap applies to: all of them, or for a capex-/opex-only sub-cap the lines tagged with that word."""
    scope = cap_scope(cap)
    if scope is None:
        return costs
    return [c for c in costs if re.search(rf"\b{scope}\b", f"{c.item} {c.basis}".lower())]


def _cost_errors(vm: ValueModelDraft, ex: RFPExtraction) -> list[str]:
    """Missing cost lines / contingency, and costs above a budget cap (same comparison as the value engine and QA)."""
    errors: list[str] = []
    if not vm.costs:
        return ["no cost lines proposed"]
    if not any(c.category == "contingency" for c in vm.costs):
        errors.append("add a contingency cost line (typically 10-20% of the other costs)")
    for c in ex.constraints:
        if c.kind != "budget_cap" or c.amount is None:
            continue
        spent = cap_compared_costs(_capped_lines(vm.costs, c), c)
        if spent > c.amount * 1.0001:
            scope = cap_scope(c)
            what = f"{scope} cost lines" if scope else "cost lines"
            period = f" within {c.period_months} months" if c.period_months else ""
            errors.append(f"{what}{period} total {spent:,.0f}, exceeding the {c.id} cap {c.amount:,.0f}; re-scope (phasing, "
                          "pilots, fewer build items) so the total incl. contingency fits")
    return errors


def _sanitise(vm: ValueModelDraft, ex: RFPExtraction, tree: IssueTree, evidence: list[EvidenceItem]) -> tuple[ValueModelDraft, list[str]]:
    """Drop unknown ids deterministically; levers left without evidence become assumptions. Returns notes."""
    ev_ids = {e.id for e in evidence}
    req_ids = {r.id for r in ex.requirements}
    kpi_ids = {k.id for k in ex.kpis}
    rc_ids = {r.id for r in tree.root_causes}
    notes: list[str] = []
    levers: list[ValueLever] = []
    taken = {lv.id for lv in vm.levers}
    seen: set[str] = set()
    for lv in vm.levers:
        ev = [e for e in lv.evidence_ids if e in ev_ids]
        lid = lv.id
        if lid in seen:  # duplicate id: next free LV number
            lid = next(f"LV-{n:02d}" for n in range(1, 1000) if f"LV-{n:02d}" not in taken)
            taken.add(lid)
        seen.add(lid)
        upd = {"id": lid, "evidence_ids": ev, "is_assumption": lv.is_assumption or not ev,
               "requirement_ids": [r for r in lv.requirement_ids if r in req_ids],
               "kpi_ids": [k for k in lv.kpi_ids if k in kpi_ids], "root_cause_ids": [r for r in lv.root_cause_ids if r in rc_ids]}
        if upd["is_assumption"] and not lv.is_assumption:
            notes.append(f"{lid}: no valid evidence left - marked as assumption")
        levers.append(lv.model_copy(update=upd))
    costs = [c.model_copy(update={"id": f"COST-{i:02d}", "evidence_ids": [e for e in c.evidence_ids if e in ev_ids]})
             for i, c in enumerate(vm.costs, start=1)]
    return vm.model_copy(update={"levers": levers, "costs": costs}), notes


def _times_100(lv: ValueLever) -> ValueLever:
    r = lv.impact_pct_of_pool
    return lv.model_copy(update={"impact_pct_of_pool": r.model_copy(update={"low": r.low * 100, "base": r.base * 100,
                                                                            "high": r.high * 100})})


def _fix_percent_units(ctx: RunContext, vm: ValueModelDraft) -> ValueModelDraft:
    """After the repair round, rescale (with a warning) levers still written as fractions: the whole money-lever set
    when it all looks like fractions, otherwise each lever whose rationale states 100x its value."""
    money = {lv.id for lv in _all_fractions(vm.levers)}
    if money:
        ctx.warn("research", STAGE, f"impact_pct_of_pool of {sorted(money)} still looked like fractions after repair "
                 "(all <= 1) - rescaled x100 to percent", step=STEP)
    else:
        money = {lv.id for lv in vm.levers if _fraction_mismatch(lv)}
        for lid in sorted(money):
            ctx.warn("research", STAGE, f"{lid}: impact_pct_of_pool is 1/100 of the percent its rationale states - "
                     "rescaled x100 to percent", step=STEP)
    if not money:
        return vm
    return vm.model_copy(update={"levers": [_times_100(lv) if lv.id in money else lv for lv in vm.levers]})


def _drop_unpooled_levers(ctx: RunContext, vm: ValueModelDraft) -> ValueModelDraft:
    """After the repair round, drop (with a warning) levers whose pool still does not exist; the value engine
    cannot size them. Raises when no money-carrying lever is left."""
    pools = {p.id for p in vm.pools}
    keep = [lv for lv in vm.levers if lv.pool_id in pools or (lv.pnl_effect == "non_financial" and not lv.pool_id)]
    dropped = [lv for lv in vm.levers if lv not in keep]
    for lv in dropped:
        ctx.warn("research", STAGE, f"{lv.id} '{lv.name}' dropped: pool_id {lv.pool_id!r} does not exist after repair", step=STEP)
    if dropped and not any(lv.pnl_effect != "non_financial" for lv in keep):
        raise ValueError(f"value model has no lever on an existing pool after repair (pools {sorted(pools)}, "
                         f"dropped {[lv.id for lv in dropped]})")
    return vm.model_copy(update={"levers": keep})


def propose_value_model(ctx: RunContext, ex: RFPExtraction, tree: IssueTree, evidence: list[EvidenceItem],
                        feedback: list[Objection] | None = None, previous: ValueModelDraft | None = None) -> ValueModelDraft:
    """Propose pools, levers and cost lines (role 'research'); writes artifact '05_value_model'.

    Every lever.pool_id must exist; the model is re-asked once with the errors, then levers that still point
    at a missing pool are dropped with a warning (raises if no money-carrying lever is left), and levers still
    written as fractions are rescaled to percents with a warning.
    With ``feedback`` the previous value model is revised rather than rebuilt: ``previous`` if given (e.g. a
    parent run's model in a revision run), else the one in the store. The prompt shows it only with feedback.
    """
    cur = ex.client.currency or "USD"
    if previous is None and feedback:
        previous = ctx.store.read_artifact("05_value_model", ValueModelDraft)
    ctx.say("research", STAGE, revising_message("value model", feedback) if feedback else "Proposing value pools, levers and costs", step=STEP)
    variables = {
        "extraction": extraction_brief(ex), "issue_tree": issue_tree_brief(tree), "evidence": evidence_brief(evidence, cur),
        "constraints": binding_constraints(ex), "currency": cur, "feedback": objections_brief(feedback or []),
        "has_feedback": bool(feedback), "previous_model": value_model_brief(previous, cur) if previous else "",
    }
    vm, _ = structured_checked(ctx, "research", "research", "05_value_model", ValueModelDraft, stage=STAGE, step=STEP,
                               variables=variables, validate=lambda m: validate_value_model(m, ex, tree, evidence))
    vm = _drop_unpooled_levers(ctx, vm)
    vm = _fix_percent_units(ctx, vm)
    vm, notes = _sanitise(vm, ex, tree, evidence)
    for n in notes:
        ctx.warn("research", STAGE, n, step=STEP)
    ctx.store.write_artifact("05_value_model", vm)
    n_ev = sum(1 for lv in vm.levers if not lv.is_assumption)
    ctx.say("research", STAGE, f"Value model: {len(vm.pools)} pools, {len(vm.levers)} levers ({n_ev} evidence-backed), "
            f"{len(vm.costs)} cost lines", step=STEP)
    return vm
