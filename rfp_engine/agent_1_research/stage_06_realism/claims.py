"""Deterministic claim register (no LLM): every statement the deck may make, with its grounding.

Order and ids are stable for identical inputs: client facts, benchmarks, lever estimates, business-case
headlines, realism verdicts -> CL-001, CL-002, ...
"""

from __future__ import annotations

from rfp_engine.agent_1_research.stage_01_intake.schema import KPITarget, RFPExtraction
from rfp_engine.agent_1_research.stage_04_evidence.schema import EvidenceItem
from rfp_engine.agent_1_research.stage_05_value_model.schema import BusinessCase, ValueModelDraft
from rfp_engine.core.briefs import kpi_change
from rfp_engine.core.format import value as fmt_value
from rfp_engine.core.schemas.common import Confidence

from .schema import Claim, TargetRealism

TIER_CONFIDENCE: dict[str, Confidence] = {"T0": "high", "T1": "high", "T2": "medium", "T3": "low", "T4": "low"}
DOWNGRADE: dict[Confidence, Confidence] = {"high": "medium", "medium": "low", "low": "low"}


def _draft(text: str, kind: str, evidence_ids: list[str], is_assumption: bool, confidence: Confidence) -> dict:
    return {"text": text, "kind": kind, "evidence_ids": evidence_ids, "is_assumption": is_assumption, "confidence": confidence}


def _client_sources(k: KPITarget, evidence: list[EvidenceItem]) -> list[str]:
    """T0 evidence for a KPI (EV-<kpi id> or a T0 item with the same metric name); else the KPI id itself."""
    ids = [e.id for e in evidence if e.tier == "T0" and (e.id == f"EV-{k.id}" or e.metric.strip().lower() == k.name.strip().lower())]
    return ids or [k.id]


def _kpi_fact(k: KPITarget, currency: str, evidence: list[EvidenceItem]) -> dict:
    cur = k.currency or currency
    base = fmt_value(k.baseline, k.unit, cur) if k.baseline is not None else "not stated (data gap)"
    if k.target is None:
        tgt = "not stated (data gap)"
    elif k.target_is_relative_pct:
        tgt = f"{k.target:+g}% vs baseline"
    else:
        tgt = fmt_value(k.target, k.unit, cur)
    horizon = f" within {k.horizon_months} months" if k.horizon_months else ""
    text = f"Client-stated {k.name}: baseline {base}; target {tgt}{horizon} (required change: {kpi_change(k, currency)})."
    return _draft(text, "fact", _client_sources(k, evidence), False, "high")


def _benchmark(e: EvidenceItem, currency: str) -> dict:
    val = fmt_value(e.value, e.unit, currency)
    if e.range_low is not None and e.range_high is not None:
        val += f" (range {fmt_value(e.range_low, e.unit, currency)}-{fmt_value(e.range_high, e.unit, currency)})"
    ctx = ", ".join(str(x) for x in (e.segment, e.geography, e.year) if x)
    prefix = "Vendor-reported: " if e.vendor_reported else ""
    conf = TIER_CONFIDENCE[e.tier]
    if e.support == "partial" or e.vendor_reported:
        conf = DOWNGRADE[conf]
    return _draft(f"{prefix}{e.publisher}: {e.metric} {val}" + (f" ({ctx})" if ctx else "") + ".", "benchmark", [e.id], False, conf)


def _lever_estimates(vm: ValueModelDraft, bc: BusinessCase | None, currency: str) -> list[dict]:
    pools = {p.id: p for p in vm.pools}
    steps = {w.lever_id: w for w in bc.waterfall} if bc else {}
    out = []
    for lv in vm.levers:
        r = lv.impact_pct_of_pool
        pool = pools.get(lv.pool_id)
        text = f"{lv.name}: captures {r.low:g}-{r.high:g}% (base {r.base:g}%) of {pool.name if pool else lv.pool_id}"
        if lv.id in steps:
            rr = steps[lv.id].annual_run_rate
            text += f", {fmt_value(rr.low, 'currency', currency)}-{fmt_value(rr.high, 'currency', currency)} a year at full run-rate"
        text += f", from month {lv.start_month}."
        assumed = lv.is_assumption or not lv.evidence_ids  # an estimate with no evidence is an assumption
        out.append(_draft(text, "estimate", list(lv.evidence_ids), assumed, "low" if assumed else "medium"))
    return out


def _headline_is_assumption(vm: ValueModelDraft | None, bc: BusinessCase) -> bool:
    """A headline is an assumption when assumption-only levers drive more than half of the base run-rate."""
    if vm is None:
        return True
    assumed = {lv.id for lv in vm.levers if lv.is_assumption}
    total = sum(w.annual_run_rate.base for w in bc.waterfall)
    if total <= 0:
        return True
    return sum(w.annual_run_rate.base for w in bc.waterfall if w.lever_id in assumed) / total > 0.5


def _headlines(bc: BusinessCase, vm: ValueModelDraft | None) -> list[dict]:
    cur = bc.currency
    m = lambda v: fmt_value(v, "currency", cur)
    ev = sorted({e for lv in (vm.levers if vm else []) for e in lv.evidence_ids})
    assumed = _headline_is_assumption(vm, bc) or not ev
    conf: Confidence = "low" if assumed else "medium"
    rr, cum, roi = bc.annual_run_rate_total, bc.cumulative_benefit_horizon, bc.roi_horizon
    out = [
        _draft(f"Annual run-rate benefit at full ramp: {m(rr.low)}-{m(rr.high)} (base {m(rr.base)}), net of pool overlaps.",
               "estimate", ev, assumed, conf),
        _draft(f"Cumulative benefit over {bc.horizon_months} months: {m(cum.low)}-{m(cum.high)} (base {m(cum.base)}).",
               "estimate", ev, assumed, conf),
    ]
    cost_txt = f"Programme cost {m(bc.costs_total)}"
    if bc.budget_cap is not None:
        cost_txt += f" against a cap of {m(bc.budget_cap)} (headroom {m(bc.budget_headroom or 0.0)})"
    cost_ev = sorted({e for c in (vm.costs if vm else []) for e in c.evidence_ids})
    cost_assumed = vm is None or not cost_ev or any(c.is_assumption for c in vm.costs)  # ungrounded -> assumption
    out.append(_draft(cost_txt + ".", "estimate", cost_ev, cost_assumed, "medium"))
    roi_txt = f"ROI over {bc.horizon_months} months: {fmt_value(roi.low, 'ratio', cur)}-{fmt_value(roi.high, 'ratio', cur)} (base {fmt_value(roi.base, 'ratio', cur)})"
    roi_txt += f"; base-case payback in month {bc.payback_month_base}." if bc.payback_month_base else "; no payback within the horizon in the base case."
    out.append(_draft(roi_txt, "estimate", ev, assumed, conf))
    if bc.ttv_months:
        ttv = bc.benefit_by_ttv_month
        out.append(_draft(f"Benefit realised by month {bc.ttv_months}: {m(ttv.low)}-{m(ttv.high)} (base {m(ttv.base)}).",
                          "estimate", ev, assumed, conf))
    wc = bc.one_off_working_capital
    if wc.high > 0:
        out.append(_draft(f"One-off working-capital release of {m(wc.low)}-{m(wc.high)} (base {m(wc.base)}), kept out of recurring "
                          "benefits and ROI.", "estimate", ev, assumed, conf))
    return out


def _realism(r: TargetRealism, names: dict[str, str]) -> dict:
    text = (f"{names.get(r.kpi_id, r.kpi_id)} target ({r.required_change}) is {r.verdict}; evidence-backed range "
            f"{r.achievable_range}; recommended target: {r.recommended_target}.")
    grounded = bool(r.evidence_ids)
    conf: Confidence = "medium" if grounded and r.verdict != "undeterminable" else "low"
    return _draft(text, "estimate", list(r.evidence_ids), not grounded, conf)


def derive_claims(ex: RFPExtraction, evidence: list[EvidenceItem], realism: list[TargetRealism],
                  business_case: BusinessCase | None, value_model: ValueModelDraft | None) -> list[Claim]:
    """Build the claim register deterministically from extraction, evidence, value model, business case and realism."""
    cur = ex.client.currency or "USD"
    drafts = [_kpi_fact(k, cur, evidence) for k in ex.kpis]
    drafts += [_benchmark(e, cur) for e in evidence if e.tier != "T0"]
    if value_model is not None:
        drafts += _lever_estimates(value_model, business_case, cur)
    if business_case is not None:
        drafts += _headlines(business_case, value_model)
    names = {k.id: k.name for k in ex.kpis}
    drafts += [_realism(r, names) for r in realism]
    return [Claim(id=f"CL-{i:03d}", **d) for i, d in enumerate(drafts, start=1)]
