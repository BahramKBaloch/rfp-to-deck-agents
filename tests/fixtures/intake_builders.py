"""Small builders for intake objects (a KPI, a minimal extraction) shared by the stage 01 and stage 02 tests."""

from __future__ import annotations

from rfp_engine.agent_1_research.stage_01_intake.schema import ClientProfile, DeliverableSpec, KPITarget, RFPExtraction


def kpi(id: str, name: str, baseline: float | None, target: float | None, quote: str, unit: str = "currency",
        direction: str = "down", relative: bool = False, horizon: int | None = 12) -> KPITarget:
    return KPITarget(id=id, name=name, unit=unit, currency="USD" if unit == "currency" else "", baseline=baseline,
                     target=target, direction=direction, horizon_months=horizon, target_is_relative_pct=relative,
                     source_quote=quote)


def extraction(kpis: list[KPITarget]) -> RFPExtraction:
    return RFPExtraction(
        client=ClientProfile(name="Acme", industry="widgets", size_facts=[], problem_statement="", currency="USD"),
        deliverable=DeliverableSpec(format="deck", slide_min=None, slide_max=None, aspect="", layout_rules=[],
                                    required_sections=[], other=[], source_quote=""),
        kpis=kpis, constraints=[], scope_areas=[], requirements=[], evaluation_criteria=[], open_questions=[])
