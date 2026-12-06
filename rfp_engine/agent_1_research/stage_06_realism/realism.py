"""LLM judges how realistic each client KPI target is, given the evidence and the business case."""

from __future__ import annotations

from rfp_engine.agent_1_research.stage_01_intake.schema import RFPExtraction
from rfp_engine.agent_1_research.stage_04_evidence.schema import EvidenceItem
from rfp_engine.agent_1_research.stage_05_value_model.schema import BusinessCase, ValueModelDraft
from rfp_engine.core.briefs import business_case_brief, evidence_brief, extraction_brief, kpi_change, value_model_brief
from rfp_engine.core.context import RunContext
from rfp_engine.core.llm.structured import structured_checked

from .schema import RealismDrafts, TargetRealism

STAGE = "06_realism"


def validate_realism(rd: RealismDrafts, ex: RFPExtraction, evidence: list[EvidenceItem]) -> list[str]:
    """Exactly one verdict per KPI, known ids only."""
    errors: list[str] = []
    kpi_ids = [k.id for k in ex.kpis]
    got = [r.kpi_id for r in rd.items]
    errors += [f"missing realism item for {k}" for k in kpi_ids if k not in got]
    errors += [f"unknown KPI id {k}" for k in got if k not in kpi_ids]
    errors += [f"duplicate realism item for {k}" for k in set(got) if got.count(k) > 1]
    ev_ids = {e.id for e in evidence}
    for r in rd.items:
        bad = [e for e in r.evidence_ids if e not in ev_ids]
        if bad:
            errors.append(f"{r.kpi_id}: unknown evidence ids {bad}")
    return errors


def _enforce(item: TargetRealism, ex: RFPExtraction, ev_ids: set[str]) -> TargetRealism:
    """Code-owned fields: required change arithmetic, valid evidence ids, undeterminable when data is missing."""
    k = next(k for k in ex.kpis if k.id == item.kpi_id)
    upd: dict = {"required_change": kpi_change(k, ex.client.currency or "USD"),
                 "evidence_ids": [e for e in item.evidence_ids if e in ev_ids]}
    missing = [n for n, v in (("baseline", k.baseline), ("target", k.target)) if v is None]
    if missing and item.verdict != "undeterminable":
        gap = f"{k.name}: {' and '.join(missing)} not stated in the RFP"
        upd |= {"verdict": "undeterminable", "data_gaps": [*item.data_gaps, gap],
                "rationale": f"{item.rationale} (Verdict set to undeterminable by rule: {gap}.)"}
    return item.model_copy(update=upd)


def _placeholder(k_id: str, ex: RFPExtraction) -> TargetRealism:
    k = next(k for k in ex.kpis if k.id == k_id)
    return TargetRealism(kpi_id=k_id, required_change=kpi_change(k, ex.client.currency or "USD"), achievable_range="not assessed",
                         verdict="undeterminable", rationale="The realism assessment did not return a verdict for this KPI.",
                         evidence_ids=[], data_gaps=["realism not assessed"], recommended_target="confirm with client")


def assess_realism(ctx: RunContext, ex: RFPExtraction, evidence: list[EvidenceItem], business_case: BusinessCase,
                   previous: list[TargetRealism] | None = None) -> RealismDrafts:
    """One TargetRealism per KPI plus consistency findings in the client's numbers; writes artifact '06_realism'.

    ``previous`` (revision runs): the parent run's verdicts, kept for KPIs the client change did not touch, so
    unrelated verdicts do not drift with model noise."""
    cur = ex.client.currency or "USD"
    vm = ctx.store.read_artifact("05_value_model", ValueModelDraft)
    ctx.say("research", STAGE, f"Testing realism of {len(ex.kpis)} targets against evidence and the business case")
    rd, remaining = structured_checked(
        ctx, "research", "research", "06_realism", RealismDrafts, stage=STAGE,
        variables={"extraction": extraction_brief(ex), "evidence": evidence_brief(evidence, cur),
                   "business_case": business_case_brief(business_case), "value_model": value_model_brief(vm, cur),
                   "previous_verdicts": [p.model_dump(mode="json") for p in previous or []]},
        validate=lambda r: validate_realism(r, ex, evidence),
    )
    ev_ids = {e.id for e in evidence}
    by_kpi = {r.kpi_id: r for r in rd.items if r.kpi_id in {k.id for k in ex.kpis}}
    items = []
    for k in ex.kpis:
        if k.id in by_kpi:
            items.append(_enforce(by_kpi[k.id], ex, ev_ids))
        else:
            ctx.warn("research", STAGE, f"{k.id}: no realism verdict returned; recorded as undeterminable")
            items.append(_placeholder(k.id, ex))
    rd = RealismDrafts(items=items, consistency_findings=rd.consistency_findings)
    ctx.store.write_artifact("06_realism", rd)
    counts = {v: sum(1 for i in items if i.verdict == v) for v in ("realistic", "stretch", "unrealistic", "undeterminable")}
    ctx.say("research", STAGE, "Realism: " + ", ".join(f"{n} {v}" for v, n in counts.items() if n)
            + f"; {len(rd.consistency_findings)} consistency finding(s)", remaining_errors=len(remaining))
    return rd
