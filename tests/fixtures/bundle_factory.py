"""Builds a small but complete, VALID ``ArtifactBundle`` for tests (generic, fictional client).

Every deterministic check (D1-D12) passes on ``build_bundle()``; tests mutate copies of it to
exercise failure cases. Numbers on slides come from the real value engine via ``calc_catalog``.
"""

from __future__ import annotations

from rfp_engine.agent_1_research.stage_01_intake.schema import (
    ClientProfile,
    Constraint,
    DeliverableSpec,
    KPITarget,
    Requirement,
    RFPExtraction,
    ScopeArea,
)
from rfp_engine.agent_1_research.stage_04_evidence.schema import EvidenceItem, SourceCandidate
from rfp_engine.agent_1_research.stage_05_value_model.calc_refs import calc_catalog
from rfp_engine.agent_1_research.stage_05_value_model.engine import compute_business_case
from rfp_engine.agent_1_research.stage_05_value_model.schema import BusinessCase, CostLine, ValueLever, ValueModelDraft, ValuePool
from rfp_engine.agent_1_research.stage_06_realism.schema import Claim, TargetRealism
from rfp_engine.agent_2_strategy.stage_07_storyline.schema import KeyLine, Storyline
from rfp_engine.agent_2_strategy.stage_08_solution.schema import Initiative, Risk, SolutionArea, SolutionPlan
from rfp_engine.agent_2_strategy.stage_10_slides.schema import (
    Bullet,
    Callout,
    Card,
    ChartSpec,
    Column,
    DeckSpec,
    Series,
    SlideSpec,
    TableSpec,
)
from rfp_engine.core.context import ArtifactBundle
from rfp_engine.core.format import money
from rfp_engine.core.schemas.common import NumberRef, Range3

CLIENT = "Example Operations Co (fictional)"


def rfp_text(currency: str = "USD") -> str:
    """A short synthetic RFP whose quotes back every extracted item."""
    m = lambda v: money(v, currency)
    return f"""# Request for Proposal: Operations Improvement Programme

Issued by: {CLIENT}. All figures are in {currency}.

## Objectives and KPIs

| KPI | Baseline | Target | Horizon |
|---|---|---|---|
| Annual operating cost | {m(20e6)} | {m(17e6)} | 36 months |
| Customer satisfaction | 80% | 85% | 24 months |
| Average inventory | {m(10e6)} | {m(8e6)} | 36 months |

## Scope of work

**Process efficiency:** automation and process redesign.
**Commercial recovery:** recover revenue lost to failed orders.

## Requirements

- Reduce operating cost through automation and process redesign.
- Recover revenue lost to failed orders.
- Release working capital tied up in inventory.
- Provide a phased roadmap and a business case with costs and ROI.

## Constraints

- Total investment must not exceed {m(5e6)} over three years.
- Measurable benefits within six months.
- No replacement of the ERP platform.
- Customer satisfaction must not decline.
- Benefits must not be double-counted.
- Data quality varies by site.

## Deliverable

An executive deck of 8 to 12 slides in 16:9 format, two columns per slide.

Industry studies report that automation reduced process costs by 8% on average.
"""


def extraction(currency: str = "USD") -> RFPExtraction:
    """Extraction consistent with ``rfp_text(currency)``."""
    m = lambda v: money(v, currency)
    reqs = [
        ("R-01", "Reduce operating cost through automation and process redesign", "scope", "S-01"),
        ("R-02", "Recover revenue lost to failed orders", "scope", "S-02"),
        ("R-03", "Release working capital tied up in inventory", "scope", "S-01"),
        ("R-04", "Provide a phased roadmap and a business case with costs and ROI", "deliverable", ""),
    ]
    return RFPExtraction(
        client=ClientProfile(name=CLIENT, industry="operations", size_facts=[], problem_statement="High operating cost", currency=currency),
        deliverable=DeliverableSpec(format="executive deck", slide_min=8, slide_max=12, aspect="16:9", layout_rules=["two columns per slide"],
                                    required_sections=[], other=[], source_quote="An executive deck of 8 to 12 slides in 16:9 format"),
        kpis=[
            KPITarget(id="K-01", name="Annual operating cost", unit="currency", currency=currency, baseline=20e6, target=17e6, direction="down",
                      horizon_months=36, target_is_relative_pct=False, source_quote=f"| Annual operating cost | {m(20e6)} | {m(17e6)} | 36 months |"),
            KPITarget(id="K-02", name="Customer satisfaction", unit="pct", currency="", baseline=80, target=85, direction="up",
                      horizon_months=24, target_is_relative_pct=False, source_quote="| Customer satisfaction | 80% | 85% | 24 months |"),
            KPITarget(id="K-03", name="Average inventory", unit="currency", currency=currency, baseline=10e6, target=8e6, direction="down",
                      horizon_months=36, target_is_relative_pct=False, source_quote=f"| Average inventory | {m(10e6)} | {m(8e6)} | 36 months |"),
        ],
        constraints=[
            _constraint("C-01", "budget_cap", f"Total investment must not exceed {m(5e6)} over three years", amount=5e6, currency=currency, period_months=36),
            _constraint("C-02", "time_to_value", "Measurable benefits within six months", months=6),
            _constraint("C-03", "excluded_solution", "No replacement of the ERP platform", solution="ERP replacement"),
            _constraint("C-04", "must_not_degrade", "Customer satisfaction must not decline", metric="customer satisfaction"),
            _constraint("C-05", "accounting_rule", "Benefits must not be double-counted", rule="no double counting"),
            _constraint("C-06", "data_condition", "Data quality varies by site", rule="uneven data quality"),
        ],
        scope_areas=[
            ScopeArea(id="S-01", name="Process efficiency", items=["automation", "process redesign"], source_quote="Process efficiency:** automation and process redesign"),
            ScopeArea(id="S-02", name="Commercial recovery", items=["failed orders"], source_quote="Commercial recovery:** recover revenue lost to failed orders"),
        ],
        requirements=[Requirement(id=i, text=t, category=c, scope_area_id=s, must_have=True, source_quote=t) for i, t, c, s in reqs],
        evaluation_criteria=[],
        open_questions=[],
    )


def _constraint(cid: str, kind: str, text: str, *, amount: float | None = None, currency: str = "", period_months: int | None = None,
                months: int | None = None, solution: str = "", metric: str = "", rule: str = "") -> Constraint:
    return Constraint(id=cid, kind=kind, text=text, amount=amount, currency=currency, period_months=period_months, months=months,
                      solution=solution, metric=metric, threshold=None, rule=rule, is_ambiguous=False, ambiguity_note="", source_quote=text)


def value_model() -> ValueModelDraft:
    """Three pools (cost, revenue, working capital), four levers, two cost lines (total 4.0M vs a 5M cap)."""
    def lever(lid: str, name: str, pool: str, pnl: str, impact: tuple[float, float, float], start: int, ramp: int,
              req: str, scope: str, kpi: str, evidence: list[str]) -> ValueLever:
        return ValueLever(id=lid, name=name, scope_area_id=scope, requirement_ids=[req], root_cause_ids=[], kpi_ids=[kpi],
                          mechanism=f"{name} applied to the {pool} baseline", pool_id=pool, pnl_effect=pnl,
                          impact_pct_of_pool=Range3(low=impact[0], base=impact[1], high=impact[2]), evidence_ids=evidence,
                          is_assumption=not evidence, start_month=start, months_to_full=ramp,
                          guardrail_metric="Customer satisfaction", rationale=f"{name} rationale")

    return ValueModelDraft(
        pools=[
            ValuePool(id="POOL-OPEX", name="Addressable operating cost", baseline_annual=20e6, source="K-01", kind="cost_reduction", margin_rate=None, note=""),
            ValuePool(id="POOL-REV", name="Revenue lost to failed orders", baseline_annual=4e6, source="ASSUMPTION: failed-order revenue",
                      kind="revenue_margin", margin_rate=0.3, note=""),
            ValuePool(id="POOL-INV", name="Excess inventory", baseline_annual=10e6, source="K-03", kind="working_capital_one_off", margin_rate=None, note=""),
        ],
        levers=[
            lever("LV-01", "Workflow automation", "POOL-OPEX", "cost_reduction", (5, 8, 10), 2, 6, "R-01", "S-01", "K-01", ["EV-001"]),
            lever("LV-02", "Process redesign", "POOL-OPEX", "cost_reduction", (3, 5, 7), 4, 6, "R-01", "S-01", "K-01", ["EV-002"]),
            lever("LV-03", "Order failure recovery", "POOL-REV", "revenue_margin", (20, 25, 30), 3, 6, "R-02", "S-02", "K-01", []),
            lever("LV-04", "Inventory right-sizing", "POOL-INV", "working_capital_one_off", (10, 20, 25), 6, 1, "R-03", "S-01", "K-03", []),
        ],
        costs=[
            CostLine(id="COST-01", item="Automation software", category="software", y1=900_000, y2=400_000, y3=400_000,
                     basis="vendor list prices (assumption)", is_assumption=True, evidence_ids=[]),
            CostLine(id="COST-02", item="Delivery team", category="people", y1=1_100_000, y2=700_000, y3=500_000,
                     basis="team plan (assumption)", is_assumption=True, evidence_ids=[]),
        ],
        assumptions=["30% of recovered revenue converts to profit"],
    )


def _sources_and_evidence(rfp: str) -> tuple[list[SourceCandidate], list[EvidenceItem]]:
    def src(sid: str, publisher: str, tier: str, status: str, reasons: list) -> SourceCandidate:
        return SourceCandidate(id=sid, url=f"https://example.org/{sid.lower()}", title=f"{publisher} report", publisher=publisher,
                               found_by_question_ids=["Q-01"], found_via="client" if tier == "T0" else "web_search", fetched=True,
                               snapshot_hash="", retrieved_at="2026-12-01T00:00:00+00:00", published_year=2024, tier=tier,
                               status=status, reject_reasons=reasons, rationale="test source")

    def ev(eid: str, s: SourceCandidate, metric: str, value: float, unit: str, quote: str, match: str) -> EvidenceItem:
        return EvidenceItem(id=eid, source_id=s.id, url=s.url, title=s.title, publisher=s.publisher, tier=s.tier, question_id="Q-01",
                            metric=metric, definition=metric, value=value, unit=unit, range_low=None, range_high=None, geography="global",
                            year=2024, segment="operations", quote=quote, quote_match=match, support="supported", caveats="",
                            vendor_reported=s.tier == "T3")

    s1 = src("SRC-001", "National Statistics Office", "T1", "accepted", [])
    s2 = src("SRC-002", "Industry Analyst Group", "T2", "accepted", [])
    s3 = src("SRC-003", CLIENT, "T0", "accepted", [])
    s4 = src("SRC-004", "Random Blog", "T4", "rejected", ["off_topic"])
    evidence = [
        ev("EV-001", s1, "automation cost reduction", 8, "pct", "automation reduced process costs by 8% on average", "exact"),
        ev("EV-002", s2, "process redesign savings", 5, "pct", "process redesign saves 5% of addressable cost", "fuzzy"),
        ev("EV-003", s3, "annual operating cost", 20e6, "currency", "Annual operating cost", "client_rfp"),
    ]
    assert "Annual operating cost" in rfp
    return [s1, s2, s3, s4], evidence


def claims() -> list[Claim]:
    """Grounded claims plus one flagged assumption."""
    return [
        Claim(id="CL-001", text="Automation typically cuts process cost by 8%", kind="benchmark", evidence_ids=["EV-001"], is_assumption=False, confidence="high"),
        Claim(id="CL-002", text="Operating cost is the largest addressable pool", kind="fact", evidence_ids=["EV-003"], is_assumption=False, confidence="high"),
        Claim(id="CL-003", text="30% of recovered revenue converts to profit", kind="assumption", evidence_ids=[], is_assumption=True, confidence="medium"),
        Claim(id="CL-004", text="Process redesign typically saves 5% of addressable cost", kind="benchmark", evidence_ids=["EV-002"], is_assumption=False, confidence="medium"),
        Claim(id="CL-005", text="Start with automation quick wins, then redesign", kind="recommendation", evidence_ids=["EV-001", "EV-002"], is_assumption=False, confidence="medium"),
    ]


def solution() -> SolutionPlan:
    """Four initiatives across two scope areas, each mapped to requirements and levers."""
    def ini(iid: str, name: str, scope: str, reqs: list[str], levers: list[str], phase: str, start: int, end: int) -> Initiative:
        return Initiative(id=iid, name=name, scope_area_id=scope, requirement_ids=reqs, lever_ids=levers, description=f"{name} on the existing ERP data",
                          phase=phase, start_month=start, end_month=end, dependencies=[], no_harm_guardrail="Customer satisfaction", risks=[])

    return SolutionPlan(
        areas=[
            SolutionArea(scope_area_id="S-01", summary="Efficiency", initiatives=[
                ini("IN-01", "Workflow automation pilot", "S-01", ["R-01"], ["LV-01"], "quick_win", 1, 6),
                ini("IN-02", "Process redesign wave", "S-01", ["R-01", "R-04"], ["LV-02"], "foundation", 4, 18),
                ini("IN-04", "Inventory right-sizing", "S-01", ["R-03"], ["LV-04"], "foundation", 6, 12),
            ], out_of_scope=["ERP replacement (excluded by the RFP)"]),
            SolutionArea(scope_area_id="S-02", summary="Recovery", initiatives=[
                ini("IN-03", "Order failure recovery", "S-02", ["R-02"], ["LV-03"], "scale", 3, 24),
            ], out_of_scope=[]),
        ],
        risks=[Risk(id="RK-01", description="Data quality varies by site", likelihood="medium", impact="medium", mitigation="Pilot on best sites", owner="COO")],
        roadmap_notes=[],
    )


class _Refs:
    """NumberRefs straight from the calc catalogue (value, unit and display as the engine formats them)."""

    def __init__(self, bundle: ArtifactBundle):
        self.items = {c["path"]: c for c in calc_catalog(bundle)}

    def __call__(self, path: str) -> NumberRef:
        c = self.items[f"CALC:{path}"]
        return NumberRef(value=c["value"], unit=c["unit"], display=c["display"], source=c["path"])


def _bullets(*items: tuple[str, list[str], list[NumberRef]]) -> list[Bullet]:
    return [Bullet(text=t, claim_ids=c, numbers=n) for t, c, n in items]


def _col(kind: str, heading: str = "", bullets: list[Bullet] | None = None, chart: ChartSpec | None = None,
         table: TableSpec | None = None, cards: list[Card] | None = None) -> Column:
    return Column(kind=kind, heading=heading, bullets=bullets or [], chart=chart, table=table, cards=cards or [])


def _slide(n: int, archetype: str, title: str, left: Column, right: Column, *, reqs: list[str], claims_: list[str] | None = None,
           evidence: list[str] | None = None, callouts: list[Callout] | None = None, section: str = "Main") -> SlideSpec:
    return SlideSpec(id=f"SL-{n:02d}", order=n, archetype=archetype, section=section, action_title=title, left=left, right=right,
                     callouts=callouts or [], footnote="", evidence_ids=evidence or [], claim_ids=claims_ or [], requirement_ids=reqs,
                     speaker_notes="")


def deck(bundle: ArtifactBundle) -> DeckSpec:
    """Eight two-column slides whose numbers are all bound to CALC / evidence / client figures."""
    cur = bundle.extraction.client.currency
    bc: BusinessCase = bundle.business_case  # type: ignore[assignment]
    ref = _Refs(bundle)
    rr, cost, cap, roi = ref("business_case.annual_run_rate_total.base"), ref("business_case.costs_total"), ref("business_case.budget_cap"), ref("business_case.roi_horizon.base")
    wc, ttv = ref("business_case.one_off_working_capital.base"), ref("business_case.benefit_by_ttv_month.base")
    names = {lv.id: lv.name for lv in bundle.value_model.levers}  # type: ignore[union-attr]
    kpi_rows = [[k.name, money(k.baseline, cur) if k.unit == "currency" else f"{k.baseline:g}%",
                 money(k.target, cur) if k.unit == "currency" else f"{k.target:g}%"] for k in bundle.extraction.kpis]
    slides = [
        _slide(1, "title", "A focused programme can cut operating cost within the client's budget and timeline",
               _col("text", bullets=_bullets(("Operations improvement proposal", [], []))),
               _col("text", bullets=_bullets(("Response to the operations improvement RFP", [], []))), reqs=["R-04"]),
        _slide(2, "exec_summary", f"Base-case benefits of {rr.display} a year for a {cost.display} investment",
               _col("bullets", bullets=_bullets((f"Run-rate benefit of {rr.display} a year (base case)", ["CL-005"], [rr]),
                                                (f"Total investment {cost.display}, within the {cap.display} cap", [], [cost, cap]))),
               _col("table", table=TableSpec(headers=["KPI", "Baseline", "Target"], rows=kpi_rows, rag_column=-1)),
               reqs=["R-01", "R-02", "R-03"], claims_=["CL-005"]),
        _slide(3, "chart_insight", "Automation and redesign drive most of the recurring benefit",
               _col("chart", chart=ChartSpec(type="waterfall", title="Run-rate benefit by lever", categories=[names[w.lever_id] for w in bc.waterfall],
                                             series=[Series(name="Base", values=[round(w.annual_run_rate.base / 1e6, 2) for w in bc.waterfall])],
                                             unit="M", data_source="CALC:business_case.annual_run_rate_total.base")),
               _col("bullets", bullets=_bullets(
                   ("Automation typically cuts process cost by 8%", ["CL-001"], [NumberRef(value=8, unit="pct", display="8%", source="EV-001")]),
                   ("Process redesign typically saves 5% of addressable cost", ["CL-004"], [NumberRef(value=5, unit="pct", display="5%", source="EV-002")]))),
               reqs=["R-01"], claims_=["CL-001", "CL-004"], evidence=["EV-001", "EV-002"]),
        _slide(4, "cards", "Four initiatives, each tied to an RFP requirement",
               _col("cards", cards=[Card(title=i.name, body=i.description, tag=i.phase) for a in bundle.solution.areas for i in a.initiatives]),  # type: ignore[union-attr]
               _col("bullets", bullets=_bullets(("Quick wins first, then redesign and scale", ["CL-005"], []))),
               reqs=["R-01", "R-02", "R-03"], claims_=["CL-005"]),
        _slide(5, "table_insight", f"The case returns {roi.display} over the horizon; inventory cash is kept separate",
               _col("table", table=TableSpec(headers=["Item", "Base case"], rows=[["Run-rate benefit", rr.display], ["Total cost", cost.display],
                                                                                   ["ROI", roi.display]], rag_column=-1)),
               _col("bullets", bullets=_bullets((f"ROI of {roi.display} on {cost.display} total cost", [], [roi, cost]),
                                                (f"Recurring benefit of {rr.display} a year at full run rate", [], [rr]),
                                                (f"One-off cash release of {wc.display}, excluded from ROI", [], [wc]),
                                                ("Revenue recovery assumes 30% converts to profit", ["CL-003"],
                                                 [NumberRef(value=30, unit="pct", display="30%", source="ASSUMPTION:CL-003")]))),
               reqs=["R-03", "R-04"], callouts=[Callout(kind="assumption", text="Profit conversion of recovered revenue is an assumption")]),
        _slide(6, "roadmap", f"Quick wins deliver {ttv.display} of benefit inside the first six months",
               _col("table", table=TableSpec(headers=["Phase", "Months", "Initiatives"], rows=[["Quick wins", "1-6", "Workflow automation pilot"],
                                                                                              ["Foundation", "4-18", "Process redesign wave"],
                                                                                              ["Scale", "3-24", "Order failure recovery"]], rag_column=-1)),
               _col("bullets", bullets=_bullets((f"Benefit realised by month 6: {ttv.display} (base case)", [], [ttv]))), reqs=["R-04"]),
        _slide(7, "risks", "Risks are manageable with pilots and guardrails",
               _col("table", table=TableSpec(headers=["Risk", "Mitigation"], rows=[["Data quality varies by site", "Pilot on best sites"]], rag_column=-1)),
               _col("bullets", bullets=_bullets(("Customer satisfaction is tracked as a guardrail for every initiative", [], []),
                                                ("No ERP replacement: the plan integrates with the existing ERP", [], []))), reqs=["R-04"]),
        _slide(8, "two_text", "Targets are realistic except the full operating cost reduction, which is a stretch",
               _col("bullets", bullets=_bullets(("Annual operating cost target is a stretch", ["CL-002"], []),
                                                ("Customer satisfaction target is realistic", [], []),
                                                ("Average inventory target is realistic", [], []))),
               _col("bullets", bullets=_bullets(("Next step: confirm baselines in a two-week diagnostic", [], []))),
               reqs=["R-01", "R-03"], claims_=["CL-002"]),
    ]
    return DeckSpec(title="Operations improvement proposal", subtitle="", client_name=CLIENT, slides=slides)


def realism() -> list[TargetRealism]:
    """A verdict for every KPI."""
    return [TargetRealism(kpi_id=k, required_change="", achievable_range="", verdict=v, rationale="", evidence_ids=[], data_gaps=[], recommended_target="")
            for k, v in (("K-01", "stretch"), ("K-02", "realistic"), ("K-03", "realistic"))]


def build_bundle(currency: str = "USD") -> ArtifactBundle:
    """A complete, valid bundle on which every deterministic check passes."""
    text = rfp_text(currency)
    ex = extraction(currency)
    vm = value_model()
    sources, evidence = _sources_and_evidence(text)
    b = ArtifactBundle(rfp_text=text, extraction=ex, sources=sources, evidence=evidence, claims=claims(), value_model=vm,
                       business_case=compute_business_case(vm, ex), realism=realism(), solution=solution())
    b.storyline = Storyline(situation="", complication="", question="", answer="", governing_thought="",
                            key_lines=[KeyLine(message="Automation first", claim_ids=["CL-001"])])
    b.deck = deck(b)
    return b


def slide(bundle: ArtifactBundle, sid: str):
    """The deck slide with this id (tests use it to edit one slide of a bundle)."""
    return next(s for s in bundle.deck.slides if s.id == sid)
