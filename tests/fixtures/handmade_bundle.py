"""Hand-written artifacts for offline tests and the agent smoke run.

Horizon Retail (USD): a full research pack (extraction, constraint review, issue tree, evidence, value
model, business case, realism) plus a tiny ghost deck and deck. Northbridge (GBP): extraction only, with a
KPI whose baseline is missing. Evidence items are FIXTURES (example.org URLs, "Fixture" publishers) -
plausible values for exercising the pipeline, not real citations.
"""

from __future__ import annotations

from pathlib import Path

from rfp_engine.agent_1_research.stage_01_intake.schema import (
    ClientProfile,
    Constraint,
    DeliverableSpec,
    KPITarget,
    Requirement,
    RFPExtraction,
    ScopeArea,
)
from rfp_engine.agent_1_research.stage_02_constraints.schema import ConflictDraft, ConstraintReview
from rfp_engine.agent_1_research.stage_03_issue_tree.schema import IssueNode, IssueTree, ResearchQuestion, RootCause
from rfp_engine.agent_1_research.stage_04_evidence.schema import EvidenceItem
from rfp_engine.agent_1_research.stage_05_value_model.schema import (
    BusinessCase,
    CostLine,
    ValueLever,
    ValueModelDraft,
    ValuePool,
    WaterfallStep,
)
from rfp_engine.agent_1_research.stage_06_realism.schema import TargetRealism
from rfp_engine.agent_2_strategy.stage_09_ghost_deck.schema import GhostDeck, GhostSlide
from rfp_engine.agent_2_strategy.stage_10_slides.schema import Bullet, ChartSpec, Column, DeckSpec, Series, SlideSpec, TableSpec
from rfp_engine.core.context import ArtifactBundle
from rfp_engine.core.schemas.common import NumberRef, Range3

ROOT = Path(__file__).resolve().parents[2]
HORIZON_RFP = ROOT / "examples" / "rfps" / "horizon_retail" / "rfp.md"
NORTHBRIDGE_RFP = ROOT / "examples" / "rfps" / "northbridge_bank" / "rfp.md"
M = 1_000_000.0


def _c(id: str, kind: str, text: str, quote: str, **kw) -> Constraint:
    base = {"amount": None, "currency": "", "period_months": None, "months": None, "solution": "", "metric": "", "threshold": None,
            "rule": "", "is_ambiguous": False, "ambiguity_note": ""}
    return Constraint(id=id, kind=kind, text=text, source_quote=quote, **{**base, **kw})


def _k(id: str, name: str, unit: str, base: float | None, target: float | None, direction: str, quote: str,
       currency: str = "", horizon: int | None = 36) -> KPITarget:
    return KPITarget(id=id, name=name, unit=unit, currency=currency, baseline=base, target=target, direction=direction,
                     horizon_months=horizon, target_is_relative_pct=False, source_quote=quote)


# --------------------------------------------------------------------------- Horizon Retail (USD)


def horizon_extraction() -> RFPExtraction:
    """Intake output for the Horizon Retail sample brief."""
    kpis = [
        _k("K-01", "Annual revenue", "currency", 500 * M, 575 * M, "up", "| Annual revenue | $500M | $575M | +15% |", "USD"),
        _k("K-02", "Gross margin", "pct", 25, 30, "up", "| Gross margin | 25% | 30% | +5 pts |"),
        _k("K-03", "Product wastage", "currency", 15 * M, 7.5 * M, "down", "| Product wastage | $15M | $7.5M | −50% |", "USD"),
        _k("K-04", "Lost sales (stockouts)", "currency", 30 * M, 12 * M, "down", "| Lost sales (stockouts) | $30M | $12M | −60% |", "USD"),
        _k("K-05", "Average inventory", "currency", 65 * M, 48.75 * M, "down", "| Average inventory | $65M | $48.75M | −25% |", "USD"),
        _k("K-06", "Forecast accuracy", "pct", 65, 85, "up", "| Forecast accuracy | 65% | 85%+ | +20 pts |"),
        _k("K-07", "On-shelf availability", "pct", 88, 97, "up", "| On-shelf availability | 88% | 97% | +9 pts |"),
        _k("K-08", "Supplier on-time delivery", "pct", 78, 95, "up", "| Supplier on-time delivery | 78% | 95% | +17 pts |"),
    ]
    constraints = [
        _c("C-01", "budget_cap", "Total investment must not exceed $8M over three years", "≤ $8M total investment over three years",
           amount=8 * M, currency="USD", period_months=36, is_ambiguous=True,
           ambiguity_note="Does not say whether internal FTE time, licences or run costs are included."),
        _c("C-02", "time_to_value", "Measurable benefits within six months", "Measurable benefits within six months", months=6),
        _c("C-03", "excluded_solution", "No ERP replacement", "No ERP or POS replacement", solution="ERP replacement"),
        _c("C-04", "excluded_solution", "No POS replacement", "No ERP or POS replacement", solution="POS replacement"),
        _c("C-05", "data_condition", "Uneven data and supplier maturity", "Uneven data and supplier maturity",
           rule="uneven data and supplier maturity"),
        _c("C-06", "must_not_degrade", "No harm to availability, food safety or service",
           "No harm to availability, food safety or service", metric="availability, food safety, service"),
        _c("C-07", "accounting_rule", "No double-counting of financial benefits", "No double-counting of financial benefits",
           rule="no double-counting of financial benefits"),
    ]
    scope = [
        ScopeArea(id="S-01", name="Diagnostic", items=["root causes", "verified global benchmarks"],
                  source_quote="**Diagnostic:** root causes, verified global benchmarks"),
        ScopeArea(id="S-02", name="Sales growth", items=["availability", "assortment", "pricing", "promos"],
                  source_quote="**Sales growth:** availability, assortment, pricing, promos"),
        ScopeArea(id="S-03", name="Supply & demand", items=["forecasting", "replenishment", "suppliers"],
                  source_quote="**Supply & demand:** forecasting, replenishment, suppliers"),
        ScopeArea(id="S-04", name="Waste & margin", items=["expiry", "spoilage", "overstock", "shrinkage"],
                  source_quote="**Waste & margin:** expiry, spoilage, overstock, shrinkage"),
        ScopeArea(id="S-05", name="Data & AI", items=["models", "optimisation", "integration", "governance"],
                  source_quote="**Data & AI:** models, optimisation, integration, governance"),
        ScopeArea(id="S-06", name="Business case", items=["benefits", "costs", "ROI", "risks", "roadmap"],
                  source_quote="**Business case:** benefits, costs, ROI, risks, roadmap"),
    ]
    reqs = [
        Requirement(id="R-01", text="Diagnose root causes with verified global benchmarks", category="scope", scope_area_id="S-01",
                    must_have=True, source_quote="**Diagnostic:** root causes, verified global benchmarks"),
        Requirement(id="R-02", text="Grow sales through availability, assortment, pricing and promos", category="scope",
                    scope_area_id="S-02", must_have=True, source_quote="**Sales growth:** availability, assortment, pricing, promos"),
        Requirement(id="R-03", text="Improve forecasting, replenishment and supplier performance", category="scope",
                    scope_area_id="S-03", must_have=True, source_quote="**Supply & demand:** forecasting, replenishment, suppliers"),
        Requirement(id="R-04", text="Reduce expiry, spoilage, overstock and shrinkage", category="scope", scope_area_id="S-04",
                    must_have=True, source_quote="**Waste & margin:** expiry, spoilage, overstock, shrinkage"),
        Requirement(id="R-05", text="Models, optimisation, integration and governance for data & AI", category="scope",
                    scope_area_id="S-05", must_have=True, source_quote="**Data & AI:** models, optimisation, integration, governance"),
        Requirement(id="R-06", text="Business case with benefits, costs, ROI, risks and roadmap", category="scope", scope_area_id="S-06",
                    must_have=True, source_quote="**Business case:** benefits, costs, ROI, risks, roadmap"),
        Requirement(id="R-07", text="10-15 slide executive deck, 16:9, two columns per slide", category="deliverable", scope_area_id="",
                    must_have=True, source_quote="A 10–15 slide executive deck (16:9, two columns per slide)"),
        Requirement(id="R-08", text="Honest view of which targets are realistic", category="deliverable", scope_area_id="",
                    must_have=True, source_quote="an honest view of which targets are realistic"),
    ]
    return RFPExtraction(
        client=ClientProfile(name="Horizon Retail Group", industry="grocery retail",
                             size_facts=["150 stores", "4 DCs", "25,000 SKUs", "450 suppliers"],
                             problem_statement="Weak forecasts, stockouts and waste are eroding profit.", currency="USD"),
        deliverable=DeliverableSpec(format="executive deck", slide_min=10, slide_max=15, aspect="16:9", layout_rules=["two columns per slide"],
                                    required_sections=[], other=["evidence-backed", "assumptions and data gaps flagged",
                                                                 "honest view of which targets are realistic"],
                                    source_quote="A 10–15 slide executive deck (16:9, two columns per slide)"),
        kpis=kpis, constraints=constraints, scope_areas=scope, requirements=reqs, evaluation_criteria=[],
        open_questions=["Forecast accuracy formula, level and horizon are not defined",
                        "Whether wastage is booked in COGS is not stated",
                        "Whether average inventory is valued at cost or retail is not stated"],
    )


def horizon_review() -> ConstraintReview:
    """Constraint review for Horizon."""
    return ConstraintReview(
        conflicts=[ConflictDraft(constraint_ids=["C-01", "C-02"], description="Six-month benefits with an $8M cap forces a narrow pilot.")],
        ambiguities=["Budget cap coverage (licences, internal time, run costs) is not stated."],
        assumptions_we_will_make=["The $8M cap covers external fees, software and integration but not internal FTE time."],
    )


def horizon_issue_tree() -> IssueTree:
    """A small issue tree (enough for prompt rendering; the smoke run builds its own)."""
    return IssueTree(
        governing_question="How can Horizon recover availability and margin within $8M and show benefits in six months?",
        kpi_driver_notes=["Lost-sales recovery adds revenue volume, not margin rate."],
        nodes=[
            IssueNode(id="I-01", parent_id="", kpi_ids=["K-04", "K-07"], question="Why are shelves empty?", hypothesis="Forecast error."),
            IssueNode(id="I-02", parent_id="", kpi_ids=["K-03", "K-02"], question="Why is fresh waste high?", hypothesis="Over-ordering."),
            IssueNode(id="I-03", parent_id="I-01", kpi_ids=["K-06", "K-08", "K-01", "K-05"], question="Is supply unreliable?",
                      hypothesis="Supplier OTIF gaps."),
        ],
        root_causes=[
            RootCause(id="RC-01", kpi_ids=["K-04", "K-06"], issue_id="I-01", hypothesis="Store-level forecasts ignore promotions.",
                      mechanism="Under-ordering on promo SKUs.", diagnostic_test="OOS rate on promo vs non-promo SKUs.", status="hypothesis"),
            RootCause(id="RC-02", kpi_ids=["K-03"], issue_id="I-02", hypothesis="Fixed order cycles for fresh.",
                      mechanism="Overstock expires.", diagnostic_test="Waste by order cycle and category.", status="hypothesis"),
        ],
        research_questions=[
            ResearchQuestion(id="Q-01", question="Typical grocery OSA?", metric="on-shelf availability", segment="grocery",
                             geography="global", kpi_ids=["K-07"], search_queries=["grocery on-shelf availability benchmark study"]),
        ],
    )


def _ev(id: str, metric: str, value: float, unit: str, tier: str, publisher: str, lo: float | None = None, hi: float | None = None,
        vendor: bool = False, segment: str = "grocery retail") -> EvidenceItem:
    return EvidenceItem(id=id, source_id=f"SRC-{id}", url=f"https://example.org/fixture/{id.lower()}", title=f"FIXTURE {metric}",
                        publisher=publisher, tier=tier, question_id="Q-01", metric=metric, definition=metric, value=value, unit=unit,
                        range_low=lo, range_high=hi, geography="global", year=2024, segment=segment,
                        quote=f"fixture quote for {metric}", quote_match="exact", support="supported", caveats="", vendor_reported=vendor)


def horizon_evidence() -> list[EvidenceItem]:
    """Fixture evidence: one client T0 item and six external items (one vendor-reported)."""
    t0 = _ev("EV-K-01", "Annual revenue", 500 * M, "currency", "T0", "Client RFP")
    t0 = t0.model_copy(update={"quote_match": "client_rfp", "url": "", "quote": "| Annual revenue | $500M | $575M | +15% |"})
    return [
        t0,
        _ev("EV-001", "On-shelf availability, grocery average", 92, "pct", "T1", "Fixture Industry Association", 90, 95),
        _ev("EV-002", "Fresh waste reduction from ML forecasting", 25, "pct", "T2", "Fixture Consultancy", 20, 30),
        _ev("EV-003", "Out-of-stock reduction from automated replenishment", 30, "pct", "T2", "Fixture Analyst", 20, 50),
        _ev("EV-004", "Grocery gross margin, typical", 26, "pct", "T1", "Fixture Statistics Office", 24, 28),
        _ev("EV-005", "Inventory reduction from inventory optimisation", 25, "pct", "T3", "Fixture Vendor Inc", 20, 30, vendor=True),
        _ev("EV-006", "Gross margin uplift from markdown and promo optimisation", 1.5, "pts", "T2", "Fixture Consultancy", 1, 2),
    ]


def horizon_value_model() -> ValueModelDraft:
    """Three pools (lost sales, waste, inventory), four levers (two share the waste pool), five cost lines under the cap."""
    def lever(id, name, scope, pool, effect, r, ev, start, kpis):
        return ValueLever(id=id, name=name, scope_area_id=scope, requirement_ids=["R-03"], root_cause_ids=["RC-01"], kpi_ids=kpis,
                          mechanism=name, pool_id=pool, pnl_effect=effect, impact_pct_of_pool=Range3(low=r[0], base=r[1], high=r[2]),
                          evidence_ids=ev, is_assumption=not ev, start_month=start, months_to_full=12,
                          guardrail_metric="on-shelf availability", rationale="fixture")

    def cost(id, item, cat, y):
        return CostLine(id=id, item=item, category=cat, y1=y[0] * M, y2=y[1] * M, y3=y[2] * M, basis="fixture", is_assumption=True,
                        evidence_ids=[])

    return ValueModelDraft(
        pools=[
            ValuePool(id="POOL-LOST-SALES", name="Lost sales from stockouts", baseline_annual=30 * M, source="K-04", kind="revenue_margin",
                      margin_rate=0.25, note="gross margin 25%"),
            ValuePool(id="POOL-WASTE", name="Product wastage", baseline_annual=15 * M, source="K-03", kind="cost_reduction",
                      margin_rate=None, note=""),
            ValuePool(id="POOL-INVENTORY", name="Average inventory", baseline_annual=65 * M, source="K-05", kind="working_capital_one_off",
                      margin_rate=None, note="one-off cash"),
        ],
        levers=[
            lever("LV-01", "Promo-aware replenishment", "S-03", "POOL-LOST-SALES", "revenue_margin", (20, 30, 45), ["EV-003"], 3, ["K-04", "K-07"]),
            lever("LV-02", "Fresh ordering optimisation", "S-04", "POOL-WASTE", "cost_reduction", (15, 25, 30), ["EV-002"], 3, ["K-03"]),
            lever("LV-03", "Dynamic markdowns", "S-04", "POOL-WASTE", "cost_reduction", (5, 10, 15), [], 6, ["K-03", "K-02"]),
            lever("LV-04", "Safety-stock optimisation", "S-03", "POOL-INVENTORY", "working_capital_one_off", (10, 15, 25), ["EV-005"], 6, ["K-05"]),
        ],
        costs=[
            cost("COST-01", "Forecasting software", "software", (0.6, 0.8, 0.8)),
            cost("COST-02", "Integration with ERP/POS", "integration", (0.8, 0.3, 0.2)),
            cost("COST-03", "Programme team", "people", (1.4, 0.9, 0.6)),
            cost("COST-04", "Training and change", "change", (0.3, 0.2, 0.1)),
            cost("COST-05", "Contingency", "contingency", (0.4, 0.3, 0.2)),
        ],
        assumptions=["Wastage is booked in COGS, so the waste pool is not also counted in margin."],
    )


def horizon_business_case() -> BusinessCase:
    """A hand-computed business case consistent with the fixture value model (approximate)."""
    def r(lo, ba, hi):
        return Range3(low=lo * M, base=ba * M, high=hi * M)

    ramp = [0.0] * 2 + [7.13 * M / 12 * min(1.0, (m - 2) / 12) for m in range(3, 37)]
    return BusinessCase(
        currency="USD", horizon_months=36,
        waterfall=[
            WaterfallStep(lever_id="LV-01", pool_id="POOL-LOST-SALES", pool_remaining_before=30 * M, annual_run_rate=r(1.5, 2.25, 3.375),
                          cumulative_by_horizon=r(3.0, 4.5, 6.7)),
            WaterfallStep(lever_id="LV-02", pool_id="POOL-WASTE", pool_remaining_before=15 * M, annual_run_rate=r(2.25, 3.75, 4.5),
                          cumulative_by_horizon=r(4.5, 7.5, 9.0)),
            WaterfallStep(lever_id="LV-03", pool_id="POOL-WASTE", pool_remaining_before=11.25 * M, annual_run_rate=r(0.64, 1.13, 1.58),
                          cumulative_by_horizon=r(0.9, 1.6, 2.3)),
        ],
        annual_run_rate_total=r(4.39, 7.13, 9.46), benefits_by_month_base=ramp, cumulative_benefit_horizon=r(8.0, 14.0, 19.0),
        benefit_by_ttv_month=r(0.3, 0.6, 0.9), ttv_months=6, one_off_working_capital=r(6.5, 9.75, 16.25), costs_total=7.9 * M,
        costs_by_year=[3.5 * M, 2.5 * M, 1.9 * M], budget_cap=8 * M, budget_headroom=0.1 * M,
        roi_horizon=Range3(low=0.01, base=0.77, high=1.41), payback_month_base=28,
        pool_utilisation=["POOL-LOST-SALES: 30% of baseline captured", "POOL-WASTE: 33% of baseline captured"],
    )


def horizon_realism() -> list[TargetRealism]:
    """One verdict per Horizon KPI."""
    rows = [
        ("K-01", "+15% in 36 months", "+3% to +6%", "unrealistic", ["EV-K-01"], "+4% to +6% from in-scope levers"),
        ("K-02", "+5 pts in 36 months", "+1 to +2 pts", "unrealistic", ["EV-006", "EV-004"], "+1 to +2 pts"),
        ("K-03", "-50% in 36 months", "-25% to -40%", "stretch", ["EV-002"], "-30% committed, -50% stretch"),
        ("K-04", "-60% in 36 months", "-20% to -50%", "stretch", ["EV-003"], "-40% committed"),
        ("K-05", "-25% in 36 months", "-10% to -25%", "stretch", ["EV-005"], "-15% committed"),
        ("K-06", "+20 pts in 36 months", "undefined metric", "undeterminable", [], "define WMAPE at SKU-store-week first"),
        ("K-07", "+9 pts in 36 months", "+3 to +6 pts", "unrealistic", ["EV-001"], "94-95%"),
        ("K-08", "+17 pts in 36 months", "no benchmark", "undeterminable", [], "baseline by supplier tier first"),
    ]
    return [TargetRealism(kpi_id=k, required_change=rc, achievable_range=ar, verdict=v, rationale="fixture", evidence_ids=ev,
                          data_gaps=[] if ev else ["no benchmark"], recommended_target=rt) for k, rc, ar, v, ev, rt in rows]


def horizon_ghost() -> GhostDeck:
    """Three ghost slides (enough for one slide batch)."""
    return GhostDeck(slides=[
        GhostSlide(order=1, archetype="exec_summary", section="Executive summary", action_title="Availability and fresh waste hold the prize",
                   purpose="Governing thought and target view", requirement_ids=["R-08"], key_line_index=-1),
        GhostSlide(order=2, archetype="chart_insight", section="Business case", action_title="Levers return a positive ROI inside the cap",
                   purpose="Waterfall", requirement_ids=["R-06"], key_line_index=-1),
        GhostSlide(order=3, archetype="risks", section="Risks", action_title="Guardrails protect availability and food safety",
                   purpose="Risk table", requirement_ids=["R-06"], key_line_index=-1),
    ])


def _col(kind: str, heading: str, bullets: list[Bullet] | None = None, chart: ChartSpec | None = None,
         table: TableSpec | None = None) -> Column:
    return Column(kind=kind, heading=heading, bullets=bullets or [], chart=chart, table=table, cards=[])


def horizon_deck() -> DeckSpec:
    """Two written slides: a bound chart slide and a slide with one unbound number (for QA rendering tests)."""
    chart = ChartSpec(type="waterfall", title="Run-rate by lever", categories=["LV-01", "LV-02"],
                      series=[Series(name="base", values=[2.25 * M, 3.75 * M])], unit="USD", data_source="CALC:waterfall")
    bound = Bullet(text="Base run-rate of $7.1M a year at full ramp", claim_ids=["CL-020"],
                   numbers=[NumberRef(value=7.13 * M, unit="currency", display="$7.1M", source="CALC:business_case.annual_run_rate_total.base")])
    s1 = SlideSpec(id="SL-01", order=1, archetype="chart_insight", section="Business case", action_title="Levers return a positive ROI",
                   left=_col("chart", "Waterfall", chart=chart), right=_col("bullets", "So what", [bound]), callouts=[],
                   footnote="Value model (computed)", evidence_ids=["EV-003"], claim_ids=["CL-020"], requirement_ids=["R-06"], speaker_notes="")
    unbound = Bullet(text="Waste falls by 40% in year one", claim_ids=[], numbers=[])
    table = TableSpec(headers=["Risk", "Mitigation"], rows=[["Data quality", "Pilot on clean categories"]], rag_column=-1)
    s2 = SlideSpec(id="SL-02", order=2, archetype="risks", section="Risks", action_title="Guardrails protect availability",
                   left=_col("table", "Risks", table=table), right=_col("bullets", "Guardrails", [unbound]), callouts=[],
                   footnote="", evidence_ids=[], claim_ids=[], requirement_ids=["R-06"], speaker_notes="")
    return DeckSpec(title="Fixture deck", subtitle="Proposal for Horizon Retail Group", client_name="Horizon Retail Group", slides=[s1, s2])


def horizon_bundle(with_deck: bool = False) -> ArtifactBundle:
    """Research pack for Horizon (claims derived by code); optionally with the fixture ghost deck and deck."""
    from rfp_engine.agent_1_research.stage_06_realism.claims import derive_claims

    ex = horizon_extraction()
    ev, vm, bc, rl = horizon_evidence(), horizon_value_model(), horizon_business_case(), horizon_realism()
    b = ArtifactBundle(rfp_text=HORIZON_RFP.read_text(), extraction=ex, constraint_review=horizon_review(), issue_tree=horizon_issue_tree(),
                       evidence=ev, value_model=vm, business_case=bc, realism=rl,
                       consistency_findings=["Lost-sales target implies a different OSA basis than the 97% target."],
                       data_gaps=["Forecast accuracy definition"], assumptions=vm.assumptions)
    b.claims = derive_claims(ex, ev, rl, bc, vm)
    if with_deck:
        b.ghost_deck = horizon_ghost()
        b.deck = horizon_deck()
    return b


# --------------------------------------------------------------------------- Northbridge (GBP)


def northbridge_extraction() -> RFPExtraction:
    """Northbridge intake (GBP): per-member money KPI, counts, minutes, scores and a KPI with no baseline."""
    q = "| {} |"
    kpis = [
        _k("K-01", "Cost-to-serve per member", "currency", 38.5, 27.0, "down", q.format("Cost-to-serve per member"), "GBP", 18),
        _k("K-02", "Assisted contact volume", "count", 7.2 * M, 5.4 * M, "down", q.format("Assisted contact volume"), "", 18),
        _k("K-03", "Digital containment rate", "pct", 22, 70, "up", q.format("Digital containment rate"), "", 12),
        _k("K-04", "First-contact resolution (FCR)", "pct", 68, 85, "up", q.format("First-contact resolution (FCR)"), "", 18),
        _k("K-05", "Average handle time (AHT), phone", "minutes", 7.4, 5.5, "down", q.format("Average handle time (AHT), phone"), "", 12),
        _k("K-06", "Member satisfaction (CSAT)", "pct", 78, 85, "up", q.format("Member satisfaction (CSAT)"), "", 18),
        _k("K-07", "Net Promoter Score (NPS)", "score", 12, 25, "up", q.format("Net Promoter Score (NPS)"), "", 24),
        _k("K-08", "Complaints received", "count", 14200, 9000, "down", q.format("Complaints received"), "", 18),
        _k("K-09", "Agent attrition (annualised)", "pct", 32, 20, "down", q.format("Agent attrition (annualised)"), "", 12),
        _k("K-10", "Customer effort score", "score", None, 2.0, "down", "| Customer effort score | to be confirmed | 2.0 | 18 months |", "", 18),
    ]
    constraints = [
        _c("C-01", "budget_cap", "Total programme investment must not exceed £6.5M",
           "Total programme investment must not exceed £6.5M.", amount=6.5 * M, currency="GBP"),
        _c("C-02", "time_to_value", "Measurable cash benefits within 9 months",
           "Measurable cash benefits must be visible within 9 months of mobilisation.", months=9),
        _c("C-03", "excluded_solution", "No core banking replacement", "Our core banking platform is out of scope",
           solution="core banking replacement"),
        _c("C-04", "must_not_degrade", "Outcomes for vulnerable members must not be harmed; every journey keeps a route to a human",
           "Outcomes for vulnerable members must not be harmed.", metric="vulnerable member outcomes; route to a human colleague"),
        _c("C-05", "other", "No branch closures in the first 12 months", "There will be no branch closures in the first 12 months",
           rule="no branch closures in months 1-12"),
        _c("C-06", "other", "No compulsory redundancies; 45-day union consultation for role, rota or headcount change",
           "There will be no compulsory redundancies.", rule="no compulsory redundancies; >= 45 days union consultation"),
        _c("C-07", "data_condition", "Member data stays in the UK and is not used to train third-party models",
           "Member data must remain in the UK and must not be used to train third-party models.",
           rule="UK data residency; no third-party model training on member data"),
        _c("C-08", "accounting_rule", "Benefits reported net of incremental run costs",
           "Benefits must be reported net of any incremental run costs.", rule="benefits net of incremental run costs"),
    ]
    areas = [("S-01", "Diagnostic and baseline", ["contact drivers", "failure demand", "cost-to-serve model"]),
             ("S-02", "Digital servicing and self-service", ["top 15 contact reasons", "conversational IVR and chatbot", "proactive notifications"]),
             ("S-03", "Contact centre operating model", ["workforce management", "routing and skills", "knowledge and agent tooling", "site strategy"]),
             ("S-04", "Vulnerable members and Consumer Duty", ["vulnerability identification", "tailored journeys", "outcome testing and Board MI"]),
             ("S-05", "Branch servicing role", ["appointment-based support", "assisted digital help"]),
             ("S-06", "Benefits case and roadmap", ["phased roadmap", "benefits case (digital shift, AHT, repeat contacts, attrition)"])]
    scope = [ScopeArea(id=i, name=n, items=it, source_quote=f"**{n}.**") for i, n, it in areas]
    reqs = [Requirement(id=f"R-{k:02d}", text=f"Deliver {n.lower()}: {', '.join(it)}", category="scope", scope_area_id=i, must_have=True,
                        source_quote=f"**{n}.**") for k, (i, n, it) in enumerate(areas, start=1)]
    reqs += [
        Requirement(id="R-07", text="Quantify savings from lower agent attrition at £6,800 recruitment and training cost per leaver",
                    category="scope", scope_area_id="S-06", must_have=True, source_quote="we estimate £6,800 in recruitment and training cost per leaver"),
        Requirement(id="R-08", text="Board-ready deck of 8-12 slides, action titles, financials in £M to one decimal, a source for every number",
                    category="deliverable", scope_area_id="", must_have=True, source_quote="Board-ready executive deck of 8 to 12 slides"),
        Requirement(id="R-09", text="Optional: comment on mortgage origination and broker servicing", category="context", scope_area_id="",
                    must_have=False, source_quote="Proposers may also wish to comment on opportunities in our mortgage origination"),
    ]
    return RFPExtraction(
        client=ClientProfile(name="Northbridge Building Society", industry="retail banking (mutual building society)",
                             size_facts=["1.2 million members", "60 branches", "two contact centres, ~860 FTE agents",
                                         "total annual servicing cost £46.2M (contact centres £29.4M, branch £12.6M, digital/other £4.2M)",
                                         "7.2M servicing contacts a year (4.1M phone, 1.6M branch, 1.1M chat/messages, 0.6M email/letters)",
                                         "~1.3M repeat contacts a year"],
                             problem_statement="Cost-to-serve has risen 19% in three years while member satisfaction has fallen.",
                             currency="GBP"),
        deliverable=DeliverableSpec(format="Board-ready executive deck", slide_min=8, slide_max=12, aspect="16:9",
                                    layout_rules=["action titles, one message per slide", "financials in £M to one decimal place",
                                                  "cite a source for every number"],
                                    required_sections=["Benefits case and roadmap"], other=["appendix permitted, not counted"],
                                    source_quote="Board-ready executive deck of 8 to 12 slides in 16:9 format"),
        kpis=kpis, constraints=constraints, scope_areas=scope, requirements=reqs,
        evaluation_criteria=["Credibility and quantification of the benefits case (30%)", "Understanding of members, colleagues and regulation (25%)",
                             "Delivery approach and time to value (20%)", "Commercials and value for money (15%)", "Team and experience (10%)"],
        open_questions=["Customer effort score baseline is not given", "Whether the £6.5M cap includes run costs is not stated"],
    )


def northbridge_bundle() -> ArtifactBundle:
    """Northbridge bundle with only the extraction and no evidence (edge case: empty research pack)."""
    return ArtifactBundle(rfp_text=NORTHBRIDGE_RFP.read_text(), extraction=northbridge_extraction())
