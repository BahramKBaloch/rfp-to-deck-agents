"""`CALC:` references - the only way a computed number may reach a slide.

Grammar (dotted path into the run's computed artifacts):
    CALC:business_case.<field>[.low|.base|.high]          e.g. CALC:business_case.roi_horizon.base
    CALC:business_case.costs_by_year[0]
    CALC:waterfall.<LEVER_ID>.<annual_run_rate|cumulative_by_horizon>.<low|base|high>
    CALC:kpi.<KPI_ID>.<baseline|target|delta|delta_pct>
    CALC:pool.<POOL_ID>.baseline_annual

`calc_catalog(bundle)` lists every resolvable reference with its value, unit and a label; the slide
writer is given this catalog and may only use these paths. `resolve(path, bundle)` is used by the
number-binding check (D3) and recompute check (D4).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from rfp_engine.core.format import value as fmt_value

if TYPE_CHECKING:
    from rfp_engine.core.context import ArtifactBundle

RANGE_FIELDS = [
    "annual_run_rate_total",
    "cumulative_benefit_horizon",
    "benefit_by_ttv_month",
    "one_off_working_capital",
    "roi_horizon",
]
SCALAR_FIELDS = ["costs_total", "budget_cap", "budget_headroom", "payback_month_base", "horizon_months", "ttv_months"]


def _kpi_values(k: Any) -> dict[str, float]:
    out: dict[str, float] = {}
    if k.baseline is not None:
        out["baseline"] = k.baseline
    if k.target is not None:
        out["target"] = k.target
    if k.baseline is not None and k.target is not None:
        if k.target_is_relative_pct:
            out["delta_pct"] = k.target
        else:
            out["delta"] = k.target - k.baseline
            if k.baseline:
                out["delta_pct"] = (k.target - k.baseline) / abs(k.baseline) * 100
    return out


def calc_catalog(bundle: ArtifactBundle) -> list[dict[str, Any]]:
    """Every number the deck may cite from computed artifacts: [{path, value, unit, display, label}]."""
    cur = bundle.extraction.client.currency or "USD"
    out: list[dict[str, Any]] = []

    def add(path: str, v: float | None, unit: str, label: str) -> None:
        if v is None:
            return
        out.append({"path": f"CALC:{path}", "value": float(v), "unit": unit, "display": fmt_value(float(v), unit, cur), "label": label})

    for k in bundle.extraction.kpis:
        unit = k.unit
        for f, v in _kpi_values(k).items():
            u = "pct" if f == "delta_pct" else ("pts" if (f == "delta" and unit == "pct") else unit)
            add(f"kpi.{k.id}.{f}", v, u, f"{k.name} {f}")

    bc = bundle.business_case
    if bc is not None:
        for f in RANGE_FIELDS:
            r = getattr(bc, f)
            unit = "ratio" if f == "roi_horizon" else "currency"
            for b in ("low", "base", "high"):
                add(f"business_case.{f}.{b}", getattr(r, b), unit, f"{f.replace('_', ' ')} ({b})")
        for f in SCALAR_FIELDS:
            v = getattr(bc, f)
            unit = "count" if f in ("payback_month_base", "horizon_months", "ttv_months") else "currency"
            add(f"business_case.{f}", v, unit, f.replace("_", " "))
        for i, v in enumerate(bc.costs_by_year):
            add(f"business_case.costs_by_year[{i}]", v, "currency", f"cost year {i + 1}")
        for w in bc.waterfall:
            for f in ("annual_run_rate", "cumulative_by_horizon"):
                r = getattr(w, f)
                for b in ("low", "base", "high"):
                    add(f"waterfall.{w.lever_id}.{f}.{b}", getattr(r, b), "currency", f"{w.lever_id} {f.replace('_', ' ')} ({b})")
    if bundle.value_model is not None:
        for p in bundle.value_model.pools:
            add(f"pool.{p.id}.baseline_annual", p.baseline_annual, "currency", f"{p.name} baseline")
    return out


def resolve(path: str, bundle: ArtifactBundle) -> float | None:
    p = path if path.startswith("CALC:") else f"CALC:{path}"
    for item in calc_catalog(bundle):
        if item["path"] == p:
            return item["value"]
    return None
