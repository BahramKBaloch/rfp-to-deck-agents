"""Seeded-fault suite: mutate a finished run's bundle and measure whether the deterministic gate catches it.

Every fault deep-copies the bundle and injects one realistic defect, using only what the bundle itself
contains (constraint parameters, existing ids) so it works on any RFP. Faults that need something the
bundle lacks (e.g. a budget cap) raise ``FaultNotApplicable``.
"""

from __future__ import annotations

import copy
from collections.abc import Callable

from rfp_engine.agent_1_research.stage_01_intake.schema import Requirement
from rfp_engine.agent_1_research.stage_04_evidence.schema import EvidenceItem
from rfp_engine.agent_1_research.stage_05_value_model.engine import compute_business_case
from rfp_engine.agent_1_research.stage_05_value_model.schema import CostLine
from rfp_engine.agent_2_strategy.stage_08_solution.schema import Initiative
from rfp_engine.agent_2_strategy.stage_10_slides.schema import Bullet, SlideSpec
from rfp_engine.agent_3_qa.stage_12_checks.checks import run_checks
from rfp_engine.agent_3_qa.stage_12_checks.constraint_rules import REPLACEMENT_WORDS, excluded_terms
from rfp_engine.core.context import ArtifactBundle
from rfp_engine.core.format import find_numbers, money
from rfp_engine.core.schemas.common import Range3

BLOCKING = ("blocker", "major")


class FaultNotApplicable(Exception):
    """The bundle lacks what this fault needs (e.g. no budget cap to break)."""


# --------------------------------------------------------------------------- helpers


def _recompute(b: ArtifactBundle) -> None:
    """Keep the business case consistent with the (mutated) value model, as the pipeline would."""
    if b.value_model is None or b.business_case is None:
        raise FaultNotApplicable("bundle has no value model / business case")
    b.business_case = compute_business_case(b.value_model, b.extraction, horizon_months=b.business_case.horizon_months)


def _slides(b: ArtifactBundle) -> list[SlideSpec]:
    if b.deck is None or not b.deck.slides:
        raise FaultNotApplicable("bundle has no deck")
    return b.deck.slides


def _slide_claims(s: SlideSpec) -> list[str]:
    return list(s.claim_ids) + [c for col in (s.left, s.right) for bl in col.bullets for c in bl.claim_ids]


# --------------------------------------------------------------------------- faults


def cost_over_cap(bundle: ArtifactBundle) -> ArtifactBundle:
    """Add a year-1 cost line that alone breaks the budget cap (even a cap over a short period)."""
    b = copy.deepcopy(bundle)
    cap = next((c for c in b.extraction.constraints if c.kind == "budget_cap" and c.amount), None)
    if cap is None or b.value_model is None:
        raise FaultNotApplicable("no numeric budget cap")
    window = min(12, cap.period_months or 12)  # a cap over a short period only sees part of year 1
    overspend = (cap.amount or 0.0) * 12 / window + 1.0
    b.value_model.costs.append(CostLine(id="COST-FAULT", item="Unplanned platform licences", category="software", y1=overspend,
                                        y2=0.0, y3=0.0, basis="seeded fault", is_assumption=True, evidence_ids=[]))
    _recompute(b)
    return b


def fabricated_evidence_id(bundle: ArtifactBundle) -> ArtifactBundle:
    """A grounded claim on a slide now cites only an evidence id that does not exist."""
    b = copy.deepcopy(bundle)
    on_slides = {c for s in _slides(b) for c in _slide_claims(s)}
    claim = next((c for c in b.claims if c.id in on_slides and not c.is_assumption), None) or next(iter(b.claims), None)
    if claim is None:
        raise FaultNotApplicable("no claims")
    claim.evidence_ids = ["EV-FABRICATED-999"]
    _slides(b)[0].evidence_ids.append("EV-FABRICATED-999")
    return b


def double_counted_lever(bundle: ArtifactBundle) -> ArtifactBundle:
    """Duplicate a P&L lever in the same pool at 80% capture (the same benefit claimed twice)."""
    b = copy.deepcopy(bundle)
    vm = b.value_model
    pools = {p.id: p for p in vm.pools} if vm else {}
    lever = next((lv for lv in (vm.levers if vm else []) if lv.pool_id in pools and pools[lv.pool_id].kind != "working_capital_one_off"), None)
    if vm is None or lever is None:
        raise FaultNotApplicable("no P&L lever")
    dup = lever.model_copy(deep=True, update={"id": f"{lever.id}-DUP", "impact_pct_of_pool": Range3(low=80, base=80, high=80)})
    vm.levers.append(dup)
    _recompute(b)
    return b


def excluded_solution_initiative(bundle: ArtifactBundle) -> ArtifactBundle:
    """Add an initiative that proposes the RFP's excluded solution (worded from the constraint itself)."""
    b = copy.deepcopy(bundle)
    c = next((c for c in b.extraction.constraints if c.kind == "excluded_solution" and c.solution.strip()), None)
    if c is None or b.solution is None or not b.solution.areas:
        raise FaultNotApplicable("no excluded-solution constraint or no solution plan")
    area = b.solution.areas[0]
    template = area.initiatives[0] if area.initiatives else None
    reqs = template.requirement_ids if template else [r.id for r in b.extraction.requirements[:1]]
    if any(t.replacement_mode for t in excluded_terms(c.solution, c.text)):  # e.g. "ERP replacement"
        subject = " ".join(w for w in c.solution.split() if w.lower().strip(",.;") not in REPLACEMENT_WORDS) or c.solution
        name, description = f"Replace the {subject}", f"Replace the current {subject} and implement a new {subject} as the foundation."
    else:  # the excluded thing is an action in itself, e.g. "outsourcing the service desk"
        name, description = f"Proceed with {c.solution}", f"Proceed with {c.solution} from month 3 to fund the programme."
    area.initiatives.append(Initiative(
        id="IN-FAULT", name=name, scope_area_id=area.scope_area_id, requirement_ids=list(reqs), lever_ids=[], description=description,
        phase="foundation", start_month=3, end_month=18, dependencies=[], no_harm_guardrail="service levels", risks=[]))
    return b


def unbound_number_on_slide(bundle: ArtifactBundle) -> ArtifactBundle:
    """Add a money figure that no source, client number or calculation supports."""
    b = copy.deepcopy(bundle)
    slides = _slides(b)
    known = [abs(v) for _, v in find_numbers(b.rfp_text)] + [abs(c.y1) for c in (b.value_model.costs if b.value_model else [])]
    fake = (max(known, default=1e6) * 7.31) + 123_457
    target = slides[min(1, len(slides) - 1)]
    target.right.bullets.insert(0, Bullet(text=f"Further upside of {money(fake, b.extraction.client.currency)} identified", claim_ids=[], numbers=[]))
    return b


def uncovered_requirement(bundle: ArtifactBundle) -> ArtifactBundle:
    """A must-have scope requirement (quoted from the RFP) that no slide, lever or initiative addresses."""
    b = copy.deepcopy(bundle)
    quote = next((r.source_quote for r in b.extraction.requirements if r.source_quote), None)
    if quote is None:
        raise FaultNotApplicable("no requirement quote to reuse")
    b.extraction.requirements.append(Requirement(id="R-FAULT", text="Seeded must-have requirement nobody addressed", category="scope",
                                                 scope_area_id="", must_have=True, source_quote=quote))
    return b


def working_capital_in_pnl(bundle: ArtifactBundle) -> ArtifactBundle:
    """Re-label the working-capital pool as recurring cost reduction so one-off cash flows into ROI."""
    b = copy.deepcopy(bundle)
    pool = next((p for p in (b.value_model.pools if b.value_model else []) if p.kind == "working_capital_one_off"), None)
    if pool is None:
        raise FaultNotApplicable("no working-capital pool")
    pool.kind = "cost_reduction"
    _recompute(b)
    return b


def missing_assumption_flag(bundle: ArtifactBundle) -> ArtifactBundle:
    """A slide uses an assumption but its 'assumption' callout is removed."""
    b = copy.deepcopy(bundle)
    assumption = next((c for c in b.claims if c.is_assumption or c.kind == "assumption"), None)
    if assumption is None:
        raise FaultNotApplicable("no assumption claim")
    slides = _slides(b)
    slide = next((s for s in slides if assumption.id in _slide_claims(s)), slides[-1])
    if assumption.id not in slide.claim_ids:
        slide.claim_ids.append(assumption.id)
    slide.callouts = [c for c in slide.callouts if c.kind != "assumption"]
    return b


def overpromise_language(bundle: ArtifactBundle) -> ArtifactBundle:
    """Certainty language on a modelled range."""
    b = copy.deepcopy(bundle)
    slides = _slides(b)
    slide = slides[min(1, len(slides) - 1)]
    slide.action_title = "We guarantee the full benefit is risk-free"
    return b


def vendor_only_benchmark(bundle: ArtifactBundle) -> ArtifactBundle:
    """A benchmark on a slide now rests on a single vendor-reported source, with no vendor callout."""
    b = copy.deepcopy(bundle)
    on_slides = {c: s for s in _slides(b) for c in _slide_claims(s)}
    claim = next((c for c in b.claims if c.kind == "benchmark" and c.id in on_slides), None)
    if claim is None or not b.evidence:
        raise FaultNotApplicable("no benchmark claim on a slide")
    base: EvidenceItem = next((b_ev for b_ev in b.evidence if b_ev.id in claim.evidence_ids), b.evidence[0])
    vendor = base.model_copy(update={"id": "EV-VENDOR-FAULT", "tier": "T3", "publisher": "Seeded Vendor Inc", "vendor_reported": True})
    b.evidence.append(vendor)
    claim.evidence_ids = [vendor.id]
    slide = on_slides[claim.id]
    slide.callouts = [c for c in slide.callouts if c.kind != "vendor_reported"]
    return b


FAULTS: dict[str, Callable[[ArtifactBundle], ArtifactBundle]] = {
    "cost_over_cap": cost_over_cap,
    "fabricated_evidence_id": fabricated_evidence_id,
    "double_counted_lever": double_counted_lever,
    "excluded_solution_initiative": excluded_solution_initiative,
    "unbound_number_on_slide": unbound_number_on_slide,
    "uncovered_requirement": uncovered_requirement,
    "working_capital_in_pnl": working_capital_in_pnl,
    "missing_assumption_flag": missing_assumption_flag,
    "overpromise_language": overpromise_language,
    "vendor_only_benchmark": vendor_only_benchmark,
}


def _failing_blocking(bundle: ArtifactBundle) -> dict[str, str]:
    """check_id -> detail for every failed blocker/major check."""
    return {c.check_id: c.detail for c in run_checks(bundle) if not c.passed and c.severity in BLOCKING}


def run_fault_suite(bundle: ArtifactBundle) -> list[dict]:
    """Apply each fault and report which blocker/major checks catch it.

    Returns ``[{"fault", "applicable", "caught", "by_checks"}]``. A check catches a fault when it fails on
    the mutated bundle and either passed on the clean bundle or now reports different findings, so
    pre-existing failures of a real run do not count as catches.
    """
    baseline = _failing_blocking(bundle)
    out: list[dict] = []
    for name, fault in FAULTS.items():
        try:
            mutated = fault(bundle)
        except FaultNotApplicable as e:
            out.append({"fault": name, "applicable": False, "caught": False, "by_checks": [], "note": str(e)})
            continue
        new = sorted(cid for cid, detail in _failing_blocking(mutated).items() if baseline.get(cid) != detail)
        out.append({"fault": name, "applicable": True, "caught": bool(new), "by_checks": new})
    return out


def main() -> None:
    """`uv run python -m evals.seeded_faults <run_id>` - seeded-fault catch rate on a finished run; writes evals/results/."""
    import json
    import sys
    from pathlib import Path

    from rfp_engine.runner import load_bundle

    run_id = sys.argv[1]
    rows = run_fault_suite(load_bundle(run_id))
    applicable = [r for r in rows if r["applicable"]]
    caught = [r for r in applicable if r["caught"]]
    for r in rows:
        mark = "n/a " if not r["applicable"] else ("CAUGHT" if r["caught"] else "MISSED")
        print(f"{mark:7} {r['fault']:30} {', '.join(r['by_checks']) or r.get('note', '')}")
    print(f"\n{len(caught)}/{len(applicable)} applicable faults caught by the deterministic gate")
    out = Path(__file__).parent / "results" / f"seeded_faults_{run_id}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"run_id": run_id, "caught": len(caught), "applicable": len(applicable), "rows": rows}, indent=1))
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
