"""D4 · Recompute — severity: blocker.

Rule: recomputing the business case from the value model gives the stated figures, and every CALC number on a slide
equals its computed value.
"""

from __future__ import annotations

from rfp_engine.agent_1_research.stage_05_value_model.engine import compute_business_case
from rfp_engine.agent_1_research.stage_05_value_model.schema import BusinessCase
from rfp_engine.core.format import find_numbers
from rfp_engine.core.schemas.common import NumberRef, Range3

from .index import REL_TOL, Index, make_result, number_matches, slide_refs
from .schema import CheckResult


def _rel_close(a: float, b: float, abs_floor: float = 1e-6) -> bool:
    return abs(a - b) <= max(REL_TOL * max(abs(a), abs(b)), abs_floor)


def _range_diff(name: str, a: Range3, b: Range3, abs_floor: float) -> list[str]:
    return [f"{name}.{s}: stated {getattr(a, s):,.4g} vs recomputed {getattr(b, s):,.4g}"
            for s in ("low", "base", "high") if not _rel_close(getattr(a, s), getattr(b, s), abs_floor)]


def _business_case_diffs(stated: BusinessCase, fresh: BusinessCase) -> list[str]:
    money_floor = max(1.0, fresh.costs_total * 1e-6)
    diffs: list[str] = []
    for f in ("annual_run_rate_total", "cumulative_benefit_horizon", "benefit_by_ttv_month", "one_off_working_capital"):
        diffs += _range_diff(f, getattr(stated, f), getattr(fresh, f), money_floor)
    diffs += _range_diff("roi_horizon", stated.roi_horizon, fresh.roi_horizon, 0.005)
    for f in ("costs_total", "budget_cap", "budget_headroom"):
        a, b = getattr(stated, f), getattr(fresh, f)
        if (a is None) != (b is None) or (a is not None and b is not None and not _rel_close(a, b, money_floor)):
            diffs.append(f"{f}: stated {a} vs recomputed {b}")
    for f in ("payback_month_base", "ttv_months", "currency"):
        if getattr(stated, f) != getattr(fresh, f):
            diffs.append(f"{f}: stated {getattr(stated, f)} vs recomputed {getattr(fresh, f)}")
    if len(stated.costs_by_year) != len(fresh.costs_by_year) or any(
            not _rel_close(a, b, money_floor) for a, b in zip(stated.costs_by_year, fresh.costs_by_year)):
        diffs.append(f"costs_by_year: stated {stated.costs_by_year} vs recomputed {fresh.costs_by_year}")
    stated_steps = {(w.lever_id, w.pool_id): w for w in stated.waterfall}
    fresh_steps = {(w.lever_id, w.pool_id): w for w in fresh.waterfall}
    if len(stated.waterfall) != len(fresh.waterfall) or set(stated_steps) != set(fresh_steps):
        diffs.append(f"waterfall levers differ: stated {sorted(k[0] for k in stated_steps)} vs recomputed {sorted(k[0] for k in fresh_steps)}")
    for key, w in fresh_steps.items():
        if key in stated_steps:
            diffs += _range_diff(f"waterfall.{key[0]}.annual_run_rate", stated_steps[key].annual_run_rate, w.annual_run_rate, money_floor)
    return diffs


def _calc_ref_ok(ref: NumberRef, resolved: float) -> bool:
    value_ok = any(_rel_close(ref.value * s, resolved) for s in (1.0, 1e3, 1e6, 1e9))
    value_ok = value_ok or (ref.unit == "pct" and _rel_close(ref.value, resolved * 100))
    shown = find_numbers(ref.display)
    display_ok = not shown or any(number_matches(v, raw, resolved) for raw, v in shown)
    return value_ok and display_ok


def check_d4(idx: Index) -> CheckResult:
    """D4: recompute the business case from the value model; every CALC NumberRef equals its computed value."""
    b = idx.bundle
    findings: list[tuple[str, str]] = []
    if b.value_model is None or b.business_case is None:
        findings.append(("business_case", "no value model / business case to verify"))
    else:
        try:
            fresh = compute_business_case(b.value_model, b.extraction, horizon_months=b.business_case.horizon_months)
            findings += [("business_case", d) for d in _business_case_diffs(b.business_case, fresh)]
        except ValueError as e:
            findings.append(("value_model", f"value engine rejects the model: {e}"))
    for s in idx.slides:
        for r in slide_refs(s):
            src = r.source.strip()
            if src.startswith("CALC:") and src in idx.catalog and not _calc_ref_ok(r, idx.catalog[src]):
                findings.append((s.id, f"'{r.display}' (value {r.value:g}) != {src} = {idx.catalog[src]:,.4g}"))
    return make_result("D4", "Recompute", "blocker", findings, "Business case recomputed and matches; all CALC numbers match")
