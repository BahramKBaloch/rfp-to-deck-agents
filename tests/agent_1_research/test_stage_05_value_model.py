"""Stage 05 Value model: the pure-Python value engine (ramps, horizons, costs, caps, errors) and the lever validator."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import handmade_bundle as hb
import pytest

from rfp_engine.agent_1_research.stage_01_intake.schema import ClientProfile, Constraint, DeliverableSpec, KPITarget, RFPExtraction
from rfp_engine.agent_1_research.stage_05_value_model.engine import (
    compute_business_case,
    costs_within_months,
    cumulative_benefit_at,
    ramp_factor,
    resolve_horizon,
)
from rfp_engine.agent_1_research.stage_05_value_model.schema import CostLine, ValueLever, ValueModelDraft, ValuePool
from rfp_engine.agent_1_research.stage_05_value_model.value_model import (
    _fix_percent_units,
    binding_constraints,
    propose_value_model,
    validate_value_model,
)
from rfp_engine.agent_3_qa.stage_14_gate.schema import Objection
from rfp_engine.core import runstore
from rfp_engine.core.briefs import value_model_brief
from rfp_engine.core.context import RunContext
from rfp_engine.core.schemas.common import Range3
from rfp_engine.core.schemas.run import RunConfig
from rfp_engine.core.tracing import Tracer

os.environ["RFP_TRACING"] = "0"
ROOT = Path(__file__).resolve().parents[2]
PARENT_VM = ROOT / "runs" / "20261206-135031-golden-baseline" / "artifacts" / "05_value_model.json"
REVISION_VM = ROOT / "runs" / "20261206-152926-golden-baseline-rev" / "artifacts" / "05_value_model.json"


def _ex(horizons: tuple[int | None, ...] = (36,), constraints: tuple[Constraint, ...] = (), currency: str = "USD") -> RFPExtraction:
    kpis = [KPITarget(id=f"K-{i:02d}", name=f"KPI {i}", unit="currency", currency=currency, baseline=1.0, target=2.0, direction="up",
                      horizon_months=h, target_is_relative_pct=False, source_quote="q") for i, h in enumerate(horizons, start=1)]
    return RFPExtraction(
        client=ClientProfile(name="Client", industry="any", size_facts=[], problem_statement="", currency=currency),
        deliverable=DeliverableSpec(format="deck", slide_min=None, slide_max=None, aspect="", layout_rules=[], required_sections=[], other=[], source_quote=""),
        kpis=kpis, constraints=list(constraints), scope_areas=[], requirements=[], evaluation_criteria=[], open_questions=[])


def _c(kind: str, *, amount: float | None = None, months: int | None = None, period: int | None = None, currency: str = "") -> Constraint:
    return Constraint(id=f"C-{kind}", kind=kind, text=kind, amount=amount, currency=currency, period_months=period, months=months, solution="",
                      metric="", threshold=None, rule="", is_ambiguous=False, ambiguity_note="", source_quote="q")


def _pool(pid: str, baseline: float, kind: str = "cost_reduction", margin: float | None = None) -> ValuePool:
    return ValuePool(id=pid, name=pid, baseline_annual=baseline, source="ASSUMPTION: test", kind=kind, margin_rate=margin, note="")


def _lever(lid: str, pool: str, pct: float | tuple[float, float, float], start: int = 1, ramp: int = 1, pnl: str = "cost_reduction") -> ValueLever:
    lo, ba, hi = (pct, pct, pct) if isinstance(pct, (int, float)) else pct
    return ValueLever(id=lid, name=lid, scope_area_id="", requirement_ids=[], root_cause_ids=[], kpi_ids=[], mechanism="m", pool_id=pool,
                      pnl_effect=pnl, impact_pct_of_pool=Range3(low=lo, base=ba, high=hi), evidence_ids=[], is_assumption=True,
                      start_month=start, months_to_full=ramp, guardrail_metric="g", rationale="")


def _cost(y1: float, y2: float = 0.0, y3: float = 0.0) -> CostLine:
    return CostLine(id="COST-1", item="c", category="other", y1=y1, y2=y2, y3=y3, basis="", is_assumption=True, evidence_ids=[])


def _vm(pools: list[ValuePool], levers: list[ValueLever], costs: list[CostLine] | None = None) -> ValueModelDraft:
    return ValueModelDraft(pools=pools, levers=levers, costs=costs if costs is not None else [_cost(240)], assumptions=[])


# --------------------------------------------------------------------------- basics


def test_single_lever_full_rate_roi_and_payback():
    # 10% of 1200 = 120/yr = 10/month for 36 months -> 360; cost 240 in year 1 (20/month)
    bc = compute_business_case(_vm([_pool("P", 1200)], [_lever("L1", "P", 10)]), _ex())
    assert bc.annual_run_rate_total.base == pytest.approx(120)
    assert bc.cumulative_benefit_horizon.base == pytest.approx(360)
    assert bc.benefits_by_month_base == pytest.approx([10.0] * 36)
    assert bc.costs_total == 240 and bc.costs_by_year == [240, 0, 0]
    assert bc.roi_horizon.base == pytest.approx((360 - 240) / 240)
    assert bc.payback_month_base == 24  # cumulative benefit 10m catches cumulative cost 240 at m = 24
    assert bc.currency == "USD" and bc.horizon_months == 36


def test_levers_act_on_remaining_pool_in_start_order():
    # B starts first: 50% of 1000 = 500; A then takes 50% of the remaining 500 = 250 -> 75% of the pool
    vm = _vm([_pool("P", 1000)], [_lever("A", "P", 50, start=2), _lever("B", "P", 50, start=1)])
    bc = compute_business_case(vm, _ex())
    assert [w.lever_id for w in bc.waterfall] == ["B", "A"]
    assert [w.pool_remaining_before for w in bc.waterfall] == [1000, 500]
    assert [w.annual_run_rate.base for w in bc.waterfall] == pytest.approx([500, 250])
    assert bc.annual_run_rate_total.base == pytest.approx(750)
    assert any("P: 75% of baseline captured" in u for u in bc.pool_utilisation)


def test_same_start_month_orders_by_id_and_pool_never_exceeds_baseline():
    vm = _vm([_pool("P", 1000)], [_lever("L2", "P", 100), _lever("L1", "P", 100), _lever("L3", "P", 100)])
    bc = compute_business_case(vm, _ex())
    assert [w.lever_id for w in bc.waterfall] == ["L1", "L2", "L3"]
    assert [w.annual_run_rate.base for w in bc.waterfall] == pytest.approx([1000, 0, 0])
    assert bc.annual_run_rate_total.high <= 1000


def test_scenarios_are_computed_independently():
    vm = _vm([_pool("P", 1000)], [_lever("L1", "P", (10, 20, 40)), _lever("L2", "P", (10, 10, 10))])
    bc = compute_business_case(vm, _ex())
    # low: 100 + 10% of 900 = 190; base: 200 + 80 = 280; high: 400 + 60 = 460
    assert bc.annual_run_rate_total.low == pytest.approx(190)
    assert bc.annual_run_rate_total.base == pytest.approx(280)
    assert bc.annual_run_rate_total.high == pytest.approx(460)


def test_revenue_pool_uses_margin_rate():
    bc = compute_business_case(_vm([_pool("R", 1000, "revenue_margin", 0.3)], [_lever("L", "R", 50)]), _ex())
    assert bc.annual_run_rate_total.base == pytest.approx(150)  # 500 recovered revenue x 30%
    assert not any("ASSUMPTION" in u for u in bc.pool_utilisation)


def test_revenue_pool_without_margin_defaults_to_25pct_and_records_assumption():
    bc = compute_business_case(_vm([_pool("R", 1000, "revenue_margin")], [_lever("L", "R", 50)]), _ex())
    assert bc.annual_run_rate_total.base == pytest.approx(125)
    assert any(u.startswith("R: ASSUMPTION") and "25%" in u for u in bc.pool_utilisation)


def test_working_capital_is_one_off_and_excluded_from_benefits_and_roi():
    vm = _vm([_pool("P", 1200), _pool("WC", 10_000, "working_capital_one_off")],
             [_lever("L", "P", 10), _lever("W", "WC", (10, 20, 30), pnl="working_capital_one_off")])
    bc = compute_business_case(vm, _ex())
    assert bc.one_off_working_capital.base == pytest.approx(2000)
    assert bc.one_off_working_capital.high == pytest.approx(3000)
    assert [w.lever_id for w in bc.waterfall] == ["L"]
    assert bc.annual_run_rate_total.base == pytest.approx(120)
    assert sum(bc.benefits_by_month_base) == pytest.approx(360)
    assert bc.roi_horizon.base == pytest.approx(0.5)
    assert any("WC" in u and "excluded" in u for u in bc.pool_utilisation)


def test_non_financial_lever_contributes_nothing_and_needs_no_pool():
    vm = _vm([_pool("P", 1200)], [_lever("L", "P", 10), _lever("NF", "", 50, pnl="non_financial")])
    bc = compute_business_case(vm, _ex())
    assert [w.lever_id for w in bc.waterfall] == ["L"]
    assert bc.annual_run_rate_total.base == pytest.approx(120)


# --------------------------------------------------------------------------- ramp, horizon, ttv


def test_linear_ramp():
    assert [ramp_factor(m, 3, 4) for m in range(1, 8)] == [0, 0, 0.25, 0.5, 0.75, 1.0, 1.0]
    assert ramp_factor(1, 0, 0) == 1.0  # start 0 is treated as month 1, ramp 0 as immediate
    bc = compute_business_case(_vm([_pool("P", 1200)], [_lever("L", "P", 10, start=3, ramp=4)]), _ex())
    assert bc.benefits_by_month_base[:7] == pytest.approx([0, 0, 2.5, 5, 7.5, 10, 10])
    # 2.5 + 5 + 7.5 + 31 full months x 10
    assert bc.cumulative_benefit_horizon.base == pytest.approx(15 + 310)
    assert bc.waterfall[0].cumulative_by_horizon.base == pytest.approx(325)


def test_horizon_resolution():
    assert resolve_horizon(_ex((12, 18, None))) == 18
    assert resolve_horizon(_ex((None,))) == 36
    assert resolve_horizon(_ex(()), 24) == 24
    bc = compute_business_case(_vm([_pool("P", 1200)], [_lever("L", "P", 10)]), _ex((12, 18)))
    assert bc.horizon_months == 18 and len(bc.benefits_by_month_base) == 18
    assert compute_business_case(_vm([_pool("P", 1200)], [_lever("L", "P", 10)]), _ex(), horizon_months=6).horizon_months == 6
    with pytest.raises(ValueError):
        resolve_horizon(_ex(), 0)


def test_benefit_by_time_to_value_month():
    vm = _vm([_pool("P", 1200)], [_lever("L", "P", (5, 10, 20), start=3, ramp=4)])
    bc = compute_business_case(vm, _ex(constraints=(_c("time_to_value", months=6),)))
    assert bc.ttv_months == 6
    assert bc.benefit_by_ttv_month.base == pytest.approx(25)  # 2.5 + 5 + 7.5 + 10
    assert bc.benefit_by_ttv_month.high == pytest.approx(50)
    assert cumulative_benefit_at(vm, 6).base == pytest.approx(25)
    none = compute_business_case(vm, _ex())
    assert none.ttv_months is None and none.benefit_by_ttv_month == Range3(low=0, base=0, high=0)


# --------------------------------------------------------------------------- costs and caps


def test_costs_by_year_and_monthly_spread():
    costs = [_cost(120, 240, 360)]
    assert costs_within_months(costs, 12) == pytest.approx(120)
    assert costs_within_months(costs, 18) == pytest.approx(240)  # 120 + half of 240
    assert costs_within_months(costs, 60) == pytest.approx(720)


def test_budget_cap_headroom_over_full_and_partial_period():
    vm = _vm([_pool("P", 1200)], [_lever("L", "P", 10)], [_cost(120, 240, 360)])
    full = compute_business_case(vm, _ex(constraints=(_c("budget_cap", amount=1000),)))
    assert full.budget_cap == 1000 and full.budget_headroom == pytest.approx(280)
    part = compute_business_case(vm, _ex(constraints=(_c("budget_cap", amount=1000, period=18),)))
    assert part.budget_headroom == pytest.approx(760)  # only 240 of cost falls in the first 18 months
    assert part.costs_total == 720
    none = compute_business_case(vm, _ex())
    assert none.budget_cap is None and none.budget_headroom is None


def test_total_cap_is_preferred_over_a_capex_sub_cap():
    sub = _c("budget_cap", amount=300).model_copy(update={"id": "C-capex", "text": "Capex may not exceed 300"})
    total = _c("budget_cap", amount=1000).model_copy(update={"text": "Total investment capped at 1000 (opex and capex combined)"})
    bc = compute_business_case(_vm([_pool("P", 1200)], [_lever("L", "P", 10)], [_cost(120, 240, 360)]), _ex(constraints=(sub, total)))
    assert bc.budget_cap == 1000 and bc.budget_headroom == pytest.approx(280)


def test_payback_none_when_never_recovered():
    bc = compute_business_case(_vm([_pool("P", 120)], [_lever("L", "P", 10)], [_cost(1000)]), _ex())
    assert bc.payback_month_base is None
    assert bc.roi_horizon.base < 0


# --------------------------------------------------------------------------- errors


@pytest.mark.parametrize("vm, message", [
    (_vm([_pool("P", 100)], [_lever("L", "NOPE", 10)]), "unknown pool_id 'NOPE'"),
    (_vm([_pool("P", 100)], [_lever("L", "P", (10, 20, 120))]), "within 0-100"),
    (_vm([_pool("P", 100)], [_lever("L", "P", 10), _lever("L", "P", 5)]), "Duplicate lever id"),
    (_vm([_pool("P", 100), _pool("P", 50)], [_lever("L", "P", 10)]), "Duplicate pool id"),
    (_vm([_pool("P", 100)], [_lever("L", "P", 10)], []), "no costs"),
    (_vm([_pool("R", 100, "revenue_margin", 1.5)], [_lever("L", "R", 10)]), "margin_rate"),
])
def test_invalid_drafts_raise_clear_errors(vm, message):
    with pytest.raises(ValueError, match=message):
        compute_business_case(vm, _ex())


def test_currency_comes_from_extraction():
    assert compute_business_case(_vm([_pool("P", 1200)], [_lever("L", "P", 10)]), _ex(currency="GBP")).currency == "GBP"


# --------------------------------------------------------------------------- lever validator


def test_value_model_validator():
    b = hb.horizon_bundle()
    assert validate_value_model(b.value_model, b.extraction, b.issue_tree, b.evidence) == []
    bad = b.value_model.model_copy(update={"levers": [b.value_model.levers[0].model_copy(update={"pool_id": "POOL-NOPE"})]})
    errors = validate_value_model(bad, b.extraction, b.issue_tree, b.evidence)
    assert any("pool_id POOL-NOPE does not exist" in e for e in errors)
    costly = b.value_model.model_copy(update={"costs": [c.model_copy(update={"y1": c.y1 * 3}) for c in b.value_model.costs]})
    assert any("exceeding the C-01 cap" in e for e in validate_value_model(costly, b.extraction, b.issue_tree, b.evidence))
    assert "EXCLUDED: ERP replacement" in binding_constraints(b.extraction)


def test_cost_cap_respects_sub_caps_and_cap_period():
    from rfp_engine.agent_1_research.stage_01_intake.schema import Constraint

    b = hb.horizon_bundle()
    vm, ex = b.value_model, b.extraction
    total = sum(c.y1 + c.y2 + c.y3 for c in vm.costs)
    y1 = sum(c.y1 for c in vm.costs)
    base = {"currency": "USD", "months": None, "solution": "", "metric": "", "threshold": None, "rule": "",
            "is_ambiguous": False, "ambiguity_note": "", "source_quote": ""}
    capex = Constraint(id="C-90", kind="budget_cap", text="Capex may not exceed the amount", amount=total / 10,
                       period_months=None, **base)
    within_year = Constraint(id="C-91", kind="budget_cap", text="Programme spend in year one", amount=y1 * 1.01,
                             period_months=12, **base)
    others = [c for c in ex.constraints if c.kind != "budget_cap"]
    ex2 = ex.model_copy(update={"constraints": [*others, capex, within_year]})
    errors = validate_value_model(vm, ex2, b.issue_tree, b.evidence)
    assert not any("cap" in e for e in errors), errors  # no line tagged capex; only year-1 costs count for C-91
    tagged = vm.model_copy(update={"costs": [vm.costs[0].model_copy(update={"item": vm.costs[0].item + " (capex)",
                                                                             "y1": total / 5})] + vm.costs[1:]})
    assert any("capex cost lines" in e and "C-90" in e for e in validate_value_model(tagged, ex2, b.issue_tree, b.evidence))
    assert "capex-only sub-cap" in binding_constraints(ex2)


# --------------------------------------------------------------------------- percent units (20 = 20%, never 0.2)


def _units(vm: ValueModelDraft) -> list[str]:
    b = hb.horizon_bundle()
    return [e for e in validate_value_model(vm, b.extraction, b.issue_tree, b.evidence) if "PERCENT" in e]


def _rlever(lid: str, pct: tuple[float, float, float], rationale: str, pnl: str = "cost_reduction") -> ValueLever:
    return _lever(lid, "P", pct, pnl=pnl).model_copy(update={"rationale": rationale})


def _scaled(vm: ValueModelDraft, factor: float) -> ValueModelDraft:
    def scale(lv: ValueLever) -> ValueLever:
        r = lv.impact_pct_of_pool
        return lv.model_copy(update={"impact_pct_of_pool": Range3(low=r.low * factor, base=r.base * factor, high=r.high * factor)})
    return vm.model_copy(update={"levers": [scale(lv) for lv in vm.levers]})


# the dev rehearsal's two value models in brief (pnl, low/base/high, rationale excerpt): the parent wrote percents
# (incl. a genuine 0.6% lever), the revision wrote fractions while its rationales still said "Base 20%"
PARENT_LEVERS = [
    ("cost_reduction", (5, 9, 15), "Applied to an assumed 60% fresh share gives about 8.9% of total wastage, so base 9%."),
    ("revenue_margin", (10, 25, 40), "OSA gap 88% to 97% is about 75% of gap; base recovers 25% of lost sales."),
    ("cost_reduction", (5, 10, 15), "Benefit depends on the ASSUMPTION that promo spend is 8% of revenue."),
    ("cost_reduction", (0.3, 0.6, 1.0), "Sized at 0.6% base of COGS, roughly 0.45 pt of margin."),
    ("non_financial", (0, 0, 0), "Enabler; carries no money of its own."),
]
REVISION_LEVERS = [
    ("revenue_margin", (0.1, 0.2, 0.3), "Base 20% of P-02 is an assumption that stockouts are a fifth of the pool."),
    ("revenue_margin", (0.05, 0.1, 0.15), "EV-002 (94.3% full-year OSA) gives context only."),
    ("cost_reduction", (0.1, 0.15, 0.25), "the 14.8% pilot effect scales to roughly 7% of total pool; base 15% is above that."),
    ("cost_reduction", (0.003, 0.005, 0.01), "low single-digit basis-point share of COGS is conservative."),
    ("non_financial", (0, 0, 0), "Enabler; carries no money."),
]


def _from_rows(rows: list[tuple[str, tuple[float, float, float], str]]) -> ValueModelDraft:
    return _vm([_pool("P", 1e6)], [_rlever(f"LV-{i:02d}", pct, why, pnl) for i, (pnl, pct, why) in enumerate(rows, start=1)])


def test_fraction_model_is_rejected_with_a_percent_hint():
    errors = _units(_from_rows(REVISION_LEVERS))
    assert len(errors) == 1
    assert "every impact_pct_of_pool is at most 1" in errors[0] and "20 means 20%" in errors[0]
    assert "LV-05" not in errors[0]  # the non-financial lever is not part of the units check
    assert _units(_scaled(hb.horizon_bundle().value_model, 0.01))  # a whole model written in fractions


def test_percent_model_with_a_genuine_sub_1_lever_is_accepted():
    assert _units(_from_rows(PARENT_LEVERS)) == []
    assert _units(hb.horizon_bundle().value_model) == []
    # every lever is small, but the rationale confirms the sub-1 percent: accepted
    assert _units(_vm([_pool("P", 1e9)], [_rlever("A", (0.3, 0.6, 1.0), "0.6% of COGS"), _rlever("B", (0.1, 0.2, 0.4), "tiny")])) == []
    # a single small lever is too little to call the whole model fractions
    assert _units(_vm([_pool("P", 1e9)], [_rlever("A", (0.1, 0.2, 0.3), "no number given")])) == []


def test_single_lever_rationale_mismatch_is_rejected():
    vm = _vm([_pool("P", 1e6)], [_rlever("A", (5, 9, 15), "base 9%"), _rlever("B", (0.1, 0.2, 0.3), "Base 20% of the pool, range 10-30%")])
    errors = _units(vm)
    assert len(errors) == 1 and errors[0].startswith("B: impact_pct_of_pool 0.1/0.2/0.3") and "PERCENT from 0 to 100" in errors[0]
    # a rationale that states the value itself ("0.2%"), or percents that are not 100x the value, is fine
    ok = _vm([_pool("P", 1e6)], [_rlever("A", (5, 9, 15), "base 9%"), _rlever("B", (0.1, 0.2, 0.3), "0.1-0.3% of COGS, 20% haircut")])
    assert _units(ok) == []
    assert _units(_vm([_pool("P", 1e6)], [_rlever("A", (5, 9, 15), "x"), _rlever("B", (0.1, 0.2, 0.3), "OSA 94.3%")])) == []


class _Warnings:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def warn(self, agent: str, stage: str, message: str, **_: Any) -> None:
        self.messages.append(message)


def test_fallback_rescales_fraction_models_and_mismatched_levers():
    w = _Warnings()
    fixed = _fix_percent_units(w, _from_rows(REVISION_LEVERS))
    assert [lv.impact_pct_of_pool.base for lv in fixed.levers] == pytest.approx([20, 10, 15, 0.5, 0])
    assert len(w.messages) == 1 and "rescaled x100" in w.messages[0]

    w = _Warnings()
    mixed = _vm([_pool("P", 1e6)], [_rlever("A", (5, 9, 15), "base 9%"), _rlever("B", (0.1, 0.2, 0.3), "Base 20%")])
    fixed = _fix_percent_units(w, mixed)
    assert [lv.impact_pct_of_pool.base for lv in fixed.levers] == pytest.approx([9, 20])
    assert w.messages == ["B: impact_pct_of_pool is 1/100 of the percent its rationale states - rescaled x100 to percent"]

    w = _Warnings()
    parent = _from_rows(PARENT_LEVERS)
    assert _fix_percent_units(w, parent) == parent and w.messages == []


@pytest.mark.skipif(not (PARENT_VM.exists() and REVISION_VM.exists()), reason="dev rehearsal runs not present")
def test_rehearsal_value_models():
    parent = ValueModelDraft.model_validate_json(PARENT_VM.read_text())
    revision = ValueModelDraft.model_validate_json(REVISION_VM.read_text())
    assert _units(parent) == []
    assert _fix_percent_units(_Warnings(), parent) == parent
    assert _units(revision) and "LV-01" in _units(revision)[0]
    assert _fix_percent_units(_Warnings(), revision).levers[0].impact_pct_of_pool.base == pytest.approx(20)


class _FakeLLM:
    """Stands in for LLMClient.structured: returns the queued replies and records the prompt variables."""

    def __init__(self, *replies: ValueModelDraft) -> None:
        self.replies, self.calls = list(replies), []

    def structured(self, role: str, prompt: str, schema: type, *, variables: dict[str, Any], **_: Any) -> Any:
        self.calls.append(variables)
        return self.replies.pop(0)


def _ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, llm: _FakeLLM) -> RunContext:
    monkeypatch.setattr(runstore, "RUNS_DIR", tmp_path)
    return RunContext(store=runstore.RunStore("t-vm"), llm=llm, tracer=Tracer("t", "t"), config=RunConfig(rfp_path="x.md"))


def test_propose_repairs_then_rescales_fractions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    b = hb.horizon_bundle()
    fractions = _scaled(b.value_model, 0.01)
    llm = _FakeLLM(fractions, fractions)  # the repair round does not fix it
    ctx = _ctx(tmp_path, monkeypatch, llm)
    vm = propose_value_model(ctx, b.extraction, b.issue_tree, b.evidence)
    assert len(llm.calls) == 2 and any("PERCENT" in e for e in llm.calls[1]["repair_errors"])
    assert [lv.impact_pct_of_pool for lv in vm.levers] == pytest.approx([lv.impact_pct_of_pool for lv in b.value_model.levers])
    warnings = [e.message for e in ctx.store.events() if e.type == "warning"]
    assert any("rescaled x100" in m for m in warnings)
    assert json.loads((ctx.store.artifacts / "05_value_model.json").read_text())["levers"][0]["impact_pct_of_pool"] == \
        b.value_model.levers[0].impact_pct_of_pool.model_dump()


def test_propose_uses_explicit_previous_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    b = hb.horizon_bundle()
    fb = [Objection(id="OBJ-1", round=1, raised_by="deterministic", target_id="value_model", category="logic", severity="major",
                    finding="f", check_used="c", required_fix="r", owner="value", status="open", response="", response_evidence_ids=[])]
    cur = b.extraction.client.currency or "USD"
    llm = _FakeLLM(b.value_model, b.value_model, b.value_model)
    ctx = _ctx(tmp_path, monkeypatch, llm)
    propose_value_model(ctx, b.extraction, b.issue_tree, b.evidence)  # no feedback: no previous model
    assert llm.calls[0]["has_feedback"] is False and llm.calls[0]["previous_model"] == ""
    parent = _scaled(b.value_model, 0.5)
    propose_value_model(ctx, b.extraction, b.issue_tree, b.evidence, feedback=fb, previous=parent)
    assert llm.calls[1]["has_feedback"] is True and llm.calls[1]["previous_model"] == value_model_brief(parent, cur)
    propose_value_model(ctx, b.extraction, b.issue_tree, b.evidence, feedback=fb)  # falls back to the stored model
    assert llm.calls[2]["previous_model"] == value_model_brief(b.value_model, cur)
