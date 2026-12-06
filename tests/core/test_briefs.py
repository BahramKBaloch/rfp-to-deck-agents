"""Briefs: the text renderings of artifacts that prompts receive (KPI change arithmetic, missing-data markers)."""

from __future__ import annotations

import handmade_bundle as hb

from rfp_engine.core.briefs import bundle_briefs, kpi_change


def test_kpi_change_arithmetic():
    ex = hb.horizon_extraction()
    assert kpi_change(ex.kpis[1], "USD") == "+5.0 pts, +20.0% relative in 36 months"
    assert kpi_change(ex.kpis[2], "USD") == "-$7.5M, -50.0% relative in 36 months"
    nb = hb.northbridge_extraction()
    assert kpi_change(nb.kpis[-1], "GBP") == "cannot compute: baseline not stated"
    assert kpi_change(nb.kpis[0], "GBP") == "-£11.5, -29.9% relative in 18 months"


def test_kpi_change_points_and_relative_target_without_baseline():
    from rfp_engine.agent_1_research.stage_01_intake.schema import KPITarget

    nps = KPITarget(id="K-09", name="NPS", unit="pts", currency="", baseline=12.0, target=20.0, direction="up",
                    horizon_months=18, target_is_relative_pct=False, source_quote="")
    assert kpi_change(nps, "USD") == "+8.0 pts, +66.7% relative in 18 months"  # never "++8 pts"
    rel = nps.model_copy(update={"unit": "currency", "baseline": None, "target": -50.0, "target_is_relative_pct": True})
    assert kpi_change(rel, "USD").startswith("-50.0% relative in 18 months (baseline not stated")


def test_briefs_mark_missing_data():
    briefs = bundle_briefs(hb.northbridge_bundle())
    assert "NOT STATED" in briefs["extraction"]
    assert briefs["business_case"] == "No business case computed yet."
    assert briefs["evidence"] == "No accepted evidence."
