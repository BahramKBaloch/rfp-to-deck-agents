"""Generate a complete, schema-valid recorded run so the UI can be demoed without the engine.

Usage:
    uv run python -I scripts/make_demo_runs.py                # writes runs/mock-demo and runs/mock-demo-revision
    uv run python -I scripts/make_demo_runs.py --running      # also replays mock-demo into a new run dir, live
    uv run python -I scripts/make_demo_runs.py --running --delay 0.2

The client ("Kestrel Components", fictional) and all its numbers are invented. Every artifact is built
from the Pydantic schemas and re-loaded through ``rfp_engine.ui.data`` to prove it validates.
No model calls are made.

Everything the UI explains with engine terms comes from the engine's own code, so the demo never contradicts the
legends: the intake report (stage 01 quote check), D1-D12 names and severities (``stage_12_checks.checks.CHECKS``),
one D5 result per constraint (``constraint_rules.check_constraints``), objection ids, owners and routing
(``stage_14_gate.objections``), gate decisions and reasons (``stage_14_gate.gate.decide``) and, for the revision,
the requirement diff, the 'What changed' slide and slide changes (``rfp_engine.revision.diff``).
Only the LLM outputs (critiques, responses, slide text) are hand-written.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import shutil
import sys
import textwrap
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import yaml
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.util import Inches

from rfp_engine.agent_1_research.stage_01_intake.extract import build_intake_report as engine_intake_report
from rfp_engine.agent_1_research.stage_01_intake.extract import check_quotes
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
from rfp_engine.agent_1_research.stage_04_evidence.schema import EvidenceItem, SourceCandidate
from rfp_engine.agent_1_research.stage_05_value_model.schema import (
    BusinessCase,
    CostLine,
    ValueLever,
    ValueModelDraft,
    ValuePool,
    WaterfallStep,
)
from rfp_engine.agent_1_research.stage_06_realism.schema import Claim, RealismDrafts, TargetRealism
from rfp_engine.agent_2_strategy.stage_07_storyline.schema import KeyLine, Storyline
from rfp_engine.agent_2_strategy.stage_08_solution.schema import Initiative, Risk, SolutionArea, SolutionPlan
from rfp_engine.agent_2_strategy.stage_09_ghost_deck.schema import GhostDeck, GhostSlide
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
from rfp_engine.agent_3_qa.stage_12_checks.checks import CHECKS
from rfp_engine.agent_3_qa.stage_12_checks.constraint_rules import check_constraints
from rfp_engine.agent_3_qa.stage_12_checks.index import LEDGER_SECTION, WHAT_CHANGED_SECTION
from rfp_engine.agent_3_qa.stage_12_checks.schema import CheckResult
from rfp_engine.agent_3_qa.stage_13_critique.schema import Critique, ObjectionDraft, RubricScore
from rfp_engine.agent_3_qa.stage_14_gate.gate import BLOCKING, decide
from rfp_engine.agent_3_qa.stage_14_gate.objections import objections_from_checks, objections_from_critique
from rfp_engine.agent_3_qa.stage_14_gate.schema import OWNER_AGENT, GateResult, Objection
from rfp_engine.agent_3_qa.stage_16_finalize.schema import TraceabilityMatrix, TraceRow
from rfp_engine.core import runstore
from rfp_engine.core.context import ArtifactBundle
from rfp_engine.core.format import money
from rfp_engine.core.schemas.common import NumberRef, Range3
from rfp_engine.core.schemas.run import LLMCallRecord, RunConfig, RunEvent, RunManifest, StageRecord
from rfp_engine.registry import STAGE_BY_ID
from rfp_engine.revision.diff import extraction_diff, place_what_changed, slide_changes, what_changed_slide
from rfp_engine.ui import data

BASE_RUN_ID = "mock-demo"
REVISION_RUN_ID = "mock-demo-revision"
CURRENCY = "EUR"
HORIZON = 36
TTV = 6
MAX_QA_ROUNDS = 3
START = datetime(2026, 12, 1, 9, 0, 0, tzinfo=UTC)

RFP_TEXT = """# Request for Proposal: Plant Performance Programme

**Issued by:** Kestrel Components (fictional), Operations Office
**Currency:** All figures in this RFP are in euros (EUR).

## 1. About us

Kestrel Components (fictional) makes precision metal parts for machinery builders. We run 3 plants with 1,150 staff and revenue of about EUR 240M a year.

Unplanned downtime, scrap and late deliveries are eroding margin and customer trust.

## 2. KPIs

| KPI | Today | Target | Horizon |
|---|---|---|---|
| Overall equipment effectiveness (OEE) | 61% | 75% | 24 months |
| Scrap rate | 4.2% | 2.5% | 18 months |
| On-time-in-full (OTIF) | 83% | 95% | 12 months |
| Unplanned downtime | 3,400 hours a year | 2,000 hours a year | 24 months |
| Inventory days | 74 days | 55 days | 24 months |
| Energy cost per unit | not measured | down 10% | 24 months |

## 3. Deliverable

Please submit a 10 to 14 slide executive deck (16:9, two columns per slide) with an implementation roadmap, a risk register and a clear statement of what you will not do.

## 4. Scope

- Diagnostic: root causes of downtime, scrap and late orders, with external benchmarks
- Maintenance & reliability: predictive maintenance, spare parts, maintenance planning
- Quality & scrap: in-line inspection, process control, supplier quality
- Planning & inventory: production scheduling, safety stock policy, S&OP
- Business case: benefits, costs, ROI, risks and roadmap

## 5. Constraints

- Total investment must not exceed EUR 5M over three years
- Measurable benefits within six months
- No replacement of our MES or ERP systems
- No increase in the safety incident rate
- No double counting of financial benefits
- Sensor coverage varies widely between plants
- Keep disruption to production minimal

## 6. Evaluation

Proposals will be judged on evidence quality, realism of targets, value for money and clarity.
"""

REVISION_REQUEST = (
    "Following our capital review the total investment cap is now EUR 4M over three years (previously EUR 5M). "
    "Please also add an energy-efficiency workstream covering compressed air, furnace scheduling and metering. "
    "All other constraints and KPI targets are unchanged."
)


@dataclass(frozen=True)
class Variant:
    """Differences between the base mock run and its revision."""

    budget_cap: float
    energy_workstream: bool


BASE = Variant(budget_cap=5_000_000, energy_workstream=False)
REVISED = Variant(budget_cap=4_000_000, energy_workstream=True)


def rfp_text(v: Variant) -> str:
    """RFP text for a variant (the revision appends the change request so every quote stays verifiable)."""
    if not v.energy_workstream:
        return RFP_TEXT
    return RFP_TEXT + "\n## Change request\n\n" + REVISION_REQUEST + "\n"


# --------------------------------------------------------------------------- stage 0-1: intake


def build_extraction(v: Variant) -> RFPExtraction:
    """Client brief, KPIs, constraints, scope and requirements (quotes are substrings of the RFP text)."""
    def kpi(i: int, name: str, unit: str, base: float | None, tgt: float | None, d: str, h: int, rel: bool, q: str) -> KPITarget:
        return KPITarget(id=f"K-{i:02d}", name=name, unit=unit, currency="", baseline=base, target=tgt, direction=d,
                         horizon_months=h, target_is_relative_pct=rel, source_quote=q)

    kpis = [
        kpi(1, "Overall equipment effectiveness", "pct", 61, 75, "up", 24, False, "| Overall equipment effectiveness (OEE) | 61% | 75% | 24 months |"),
        kpi(2, "Scrap rate", "pct", 4.2, 2.5, "down", 18, False, "| Scrap rate | 4.2% | 2.5% | 18 months |"),
        kpi(3, "On-time-in-full", "pct", 83, 95, "up", 12, False, "| On-time-in-full (OTIF) | 83% | 95% | 12 months |"),
        kpi(4, "Unplanned downtime (hours / year)", "count", 3400, 2000, "down", 24, False,
            "| Unplanned downtime | 3,400 hours a year | 2,000 hours a year | 24 months |"),
        kpi(5, "Inventory days", "days", 74, 55, "down", 24, False, "| Inventory days | 74 days | 55 days | 24 months |"),
        kpi(6, "Energy cost per unit", "pct", None, -10, "down", 24, True, "| Energy cost per unit | not measured | down 10% | 24 months |"),
    ]
    cap_quote = "Total investment must not exceed EUR 5M over three years"
    constraints = [
        _constraint(1, "budget_cap", "Total investment capped over three years", cap_quote if not v.energy_workstream else "the total investment cap is now EUR 4M over three years",
                    amount=v.budget_cap, currency=CURRENCY, period_months=36),
        _constraint(2, "time_to_value", "Measurable benefits within six months", "Measurable benefits within six months", months=6),
        _constraint(3, "excluded_solution", "No MES or ERP replacement", "No replacement of our MES or ERP systems", solution="MES or ERP replacement"),
        _constraint(4, "must_not_degrade", "Safety incident rate must not increase", "No increase in the safety incident rate",
                    metric="safety incident rate"),
        _constraint(5, "accounting_rule", "No double counting of benefits", "No double counting of financial benefits",
                    rule="no double counting"),
        _constraint(6, "data_condition", "Sensor coverage uneven across plants", "Sensor coverage varies widely between plants",
                    rule="uneven sensor coverage"),
        _constraint(7, "other", "Minimal production disruption", "Keep disruption to production minimal", rule="minimise disruption",
                    ambiguous="'Minimal' is not quantified; we assume no more than 2 planned line stoppages per plant per quarter."),
    ]
    scope = [
        ScopeArea(id="S-01", name="Diagnostic", items=["root causes", "external benchmarks"],
                  source_quote="Diagnostic: root causes of downtime, scrap and late orders, with external benchmarks"),
        ScopeArea(id="S-02", name="Maintenance & reliability", items=["predictive maintenance", "spare parts", "maintenance planning"],
                  source_quote="Maintenance & reliability: predictive maintenance, spare parts, maintenance planning"),
        ScopeArea(id="S-03", name="Quality & scrap", items=["in-line inspection", "process control", "supplier quality"],
                  source_quote="Quality & scrap: in-line inspection, process control, supplier quality"),
        ScopeArea(id="S-04", name="Planning & inventory", items=["production scheduling", "safety stock policy", "S&OP"],
                  source_quote="Planning & inventory: production scheduling, safety stock policy, S&OP"),
        ScopeArea(id="S-05", name="Business case", items=["benefits", "costs", "ROI", "risks", "roadmap"],
                  source_quote="Business case: benefits, costs, ROI, risks and roadmap"),
    ]
    reqs = [
        Requirement(id="R-01", text="Diagnose root causes of downtime, scrap and late orders with benchmarks", category="scope",
                    scope_area_id="S-01", must_have=True, source_quote=scope[0].source_quote),
        Requirement(id="R-02", text="Propose predictive maintenance and maintenance planning improvements", category="scope",
                    scope_area_id="S-02", must_have=True, source_quote=scope[1].source_quote),
        Requirement(id="R-03", text="Reduce scrap through inspection and process control", category="scope", scope_area_id="S-03",
                    must_have=True, source_quote=scope[2].source_quote),
        Requirement(id="R-04", text="Improve scheduling and safety stock policy", category="scope", scope_area_id="S-04",
                    must_have=True, source_quote=scope[3].source_quote),
        Requirement(id="R-05", text="Business case with benefits, costs, ROI, risks and roadmap", category="scope", scope_area_id="S-05",
                    must_have=True, source_quote=scope[4].source_quote),
        Requirement(id="R-06", text="10-14 slide 16:9 deck, two columns per slide", category="deliverable", scope_area_id="",
                    must_have=True, source_quote="10 to 14 slide executive deck (16:9, two columns per slide)"),
        Requirement(id="R-07", text="Include implementation roadmap, risk register and what we will not do", category="deliverable",
                    scope_area_id="", must_have=True,
                    source_quote="with an implementation roadmap, a risk register and a clear statement of what you will not do"),
        Requirement(id="R-08", text="Address every KPI target with a realism view", category="kpi", scope_area_id="", must_have=True,
                    source_quote="| KPI | Today | Target | Horizon |"),
        Requirement(id="R-09", text="Stay within investment cap and show benefits within six months", category="constraint",
                    scope_area_id="S-05", must_have=True, source_quote="Measurable benefits within six months"),
        Requirement(id="R-10", text="Evidence quality, realism, value for money and clarity", category="evaluation", scope_area_id="",
                    must_have=False, source_quote="Proposals will be judged on evidence quality, realism of targets, value for money and clarity."),
    ]
    if v.energy_workstream:
        scope.append(ScopeArea(id="S-06", name="Energy efficiency", items=["compressed air", "furnace scheduling", "metering"],
                               source_quote="add an energy-efficiency workstream covering compressed air, furnace scheduling and metering"))
        reqs.append(Requirement(id="R-11", text="Energy-efficiency workstream: compressed air, furnace scheduling, metering",
                                category="scope", scope_area_id="S-06", must_have=True, source_quote=scope[-1].source_quote))
    return RFPExtraction(
        client=ClientProfile(name="Kestrel Components (fictional)", industry="Industrial manufacturing (precision metal parts)",
                             size_facts=["3 plants", "1,150 staff", "Revenue about EUR 240M"],
                             problem_statement="Unplanned downtime, scrap and late deliveries are eroding margin and customer trust.",
                             currency=CURRENCY),
        deliverable=DeliverableSpec(format="executive deck", slide_min=10, slide_max=14, aspect="16:9", layout_rules=["two columns per slide"],
                                    required_sections=["implementation roadmap", "risk register", "what we will not do"], other=[],
                                    source_quote="10 to 14 slide executive deck (16:9, two columns per slide)"),
        kpis=kpis, constraints=constraints, scope_areas=scope, requirements=reqs,
        evaluation_criteria=["evidence quality", "realism of targets", "value for money", "clarity"],
        open_questions=["Energy cost per unit has no baseline - metering scope to be agreed",
                        "Cost of one hour of unplanned downtime is not stated - assumed from benchmarks",
                        "'Minimal disruption' is not quantified"],
    )


def _constraint(i: int, kind: str, text: str, quote: str, *, amount: float | None = None, currency: str = "",
                period_months: int | None = None, months: int | None = None, solution: str = "", metric: str = "",
                rule: str = "", ambiguous: str = "") -> Constraint:
    return Constraint(id=f"C-{i:02d}", kind=kind, text=text, amount=amount, currency=currency, period_months=period_months, months=months,
                      solution=solution, metric=metric, threshold=None, rule=rule, is_ambiguous=bool(ambiguous),
                      ambiguity_note=ambiguous, source_quote=quote)


def build_intake_report(ex: RFPExtraction, text: str) -> dict[str, Any]:
    """The '01_intake_report' exactly as stage 01 writes it (engine quote check and KPI arithmetic)."""
    return engine_intake_report(ex, check_quotes(ex, text), requote_attempted=False, magnitude_fixes=[])


def build_constraint_review() -> ConstraintReview:
    return ConstraintReview(
        conflicts=[ConflictDraft(constraint_ids=["C-02", "C-07"],
                                 description="Six-month benefits need pilots on live lines, which conflicts with minimal disruption.")],
        ambiguities=["C-07 'minimal disruption' is not quantified"],
        assumptions_we_will_make=["Pilots run in planned maintenance windows only", "Benefits measured against a 12-month pre-pilot baseline"],
    )


# --------------------------------------------------------------------------- stage 2-3: research


def build_issue_tree() -> IssueTree:
    nodes = [
        IssueNode(id="I-01", parent_id="", kpi_ids=["K-01", "K-04"], question="Why is equipment availability low?",
                  hypothesis="Reactive maintenance dominates on critical assets"),
        IssueNode(id="I-02", parent_id="", kpi_ids=["K-02"], question="Why is scrap above peers?", hypothesis="Defects are detected late in the process"),
        IssueNode(id="I-03", parent_id="", kpi_ids=["K-03", "K-05"], question="Why are orders late despite high inventory?",
                  hypothesis="Schedules ignore finite capacity, so buffers sit in the wrong place"),
        IssueNode(id="I-04", parent_id="I-01", kpi_ids=["K-04"], question="Are spare parts available when assets fail?",
                  hypothesis="Critical spares stock-outs extend repair time"),
        IssueNode(id="I-05", parent_id="", kpi_ids=["K-06"], question="Where is energy consumed per unit?", hypothesis="Unknown - no metering"),
    ]
    rcs = [
        RootCause(id="RC-01", kpi_ids=["K-01", "K-04"], issue_id="I-01", hypothesis="Run-to-failure on bottleneck assets",
                  mechanism="Unplanned stops on bottlenecks cut OEE availability", diagnostic_test="Share of maintenance hours that are reactive",
                  status="supported"),
        RootCause(id="RC-02", kpi_ids=["K-02"], issue_id="I-02", hypothesis="End-of-line inspection only",
                  mechanism="Defects propagate through later operations before detection", diagnostic_test="Scrap by operation of origin",
                  status="hypothesis"),
        RootCause(id="RC-03", kpi_ids=["K-03", "K-05"], issue_id="I-03", hypothesis="Infinite-capacity scheduling",
                  mechanism="Over-loaded weeks cause late orders and safety stock inflation", diagnostic_test="Planned vs actual load by work centre",
                  status="supported"),
        RootCause(id="RC-04", kpi_ids=["K-06"], issue_id="I-05", hypothesis="Energy use is not measured per line",
                  mechanism="No baseline means no target can be managed", diagnostic_test="Sub-metering survey", status="data_gap"),
    ]
    qs = [
        ResearchQuestion(id="Q-01", question="Typical downtime reduction from predictive maintenance in discrete manufacturing",
                         metric="unplanned downtime reduction %", segment="discrete manufacturing", geography="Europe", kpi_ids=["K-04", "K-01"],
                         search_queries=["predictive maintenance downtime reduction study"]),
        ResearchQuestion(id="Q-02", question="Scrap reduction from in-line inspection and SPC", metric="scrap rate reduction %",
                         segment="metal parts", geography="global", kpi_ids=["K-02"], search_queries=["in-line inspection scrap reduction"]),
        ResearchQuestion(id="Q-03", question="OTIF improvement from finite-capacity scheduling", metric="OTIF pts", segment="make-to-order",
                         geography="global", kpi_ids=["K-03"], search_queries=["finite capacity scheduling OTIF improvement"]),
        ResearchQuestion(id="Q-04", question="Inventory reduction from safety stock optimisation", metric="inventory days reduction %",
                         segment="manufacturing", geography="Europe", kpi_ids=["K-05"], search_queries=["safety stock optimisation inventory reduction"]),
    ]
    return IssueTree(governing_question="How can Kestrel lift OEE and delivery while cutting scrap and inventory, within EUR budget and six-month value?",
                     kpi_driver_notes=["Downtime (K-04) drives OEE availability (K-01)", "Late orders (K-03) inflate safety stock (K-05)"],
                     nodes=nodes, root_causes=rcs, research_questions=qs)


_SOURCES: list[tuple[str, str, str, int | None, str, str, list[str], str, list[str]]] = [
    # (title, publisher, tier, year, status, question, reasons, rationale, slug)
    ("Maintenance practices survey 2024", "European Maintenance Statistics Office (fictional)", "T1", 2024, "accepted", "Q-01", [],
     "Official survey with defined downtime metric", ["maint-survey"]),
    ("Predictive maintenance outcomes in discrete plants", "Institute for Production Research (fictional)", "T1", 2023, "accepted", "Q-01", [],
     "Peer-reviewed multi-plant study", ["pdm-study"]),
    ("Zero-defect manufacturing benchmark", "Northgate Advisory (fictional)", "T2", 2024, "accepted", "Q-02", [],
     "Analyst benchmark across 40 plants", ["zero-defect"]),
    ("Statistical process control in machining", "Journal of Process Quality (fictional)", "T1", 2022, "accepted", "Q-02", [],
     "Academic, matching segment", ["spc-machining"]),
    ("Scheduling and delivery performance", "Operations Benchmark Council (fictional)", "T1", 2023, "accepted", "Q-03", [],
     "Industry body benchmark, make-to-order", ["sched-otif"]),
    ("Inventory optimisation results 2024", "Meridian Partners (fictional)", "T2", 2024, "accepted", "Q-04", [],
     "Consultancy study with defined inventory-days metric", ["inv-opt"]),
    ("Vision inspection case study", "VisionCo (fictional vendor)", "T3", 2024, "accepted", "Q-02", [],
     "Vendor-reported; used only alongside T1/T2 sources", ["vision-case"]),
    ("Energy metering in metalworking", "Energy Efficiency Agency (fictional)", "T1", 2023, "accepted", "Q-04", [],
     "Used for context on metering only", ["energy-meter"]),
    ("10 AI tricks to fix your factory", "TechBlog Daily (fictional)", "T4", 2025, "rejected", "Q-01", ["low_tier_only"],
     "Press listicle, no method", ["ai-tricks"]),
    ("Downtime cost calculator", "MachineVendor (fictional)", "T3", 2021, "rejected", "Q-01", ["vendor_only_no_baseline"],
     "Vendor marketing, no baseline stated", ["dt-calc"]),
    ("Retail stock availability report", "Retail Insights (fictional)", "T2", 2024, "rejected", "Q-04", ["off_topic", "wrong_geography_or_segment"],
     "Retail, not manufacturing", ["retail-oos"]),
    ("Global quality survey 2012", "Quality Forum (fictional)", "T1", 2012, "rejected", "Q-02", ["stale"], "Older than the 8-year window", ["quality-2012"]),
    ("Premium analyst report: smart factories", "Paywalled Research (fictional)", "T2", None, "rejected", "Q-03", ["paywalled_or_unfetchable"],
     "Snapshot could not be fetched", ["paywalled"]),
    ("Supplier quality page", "Unknown site (fictional)", "T4", 2024, "rejected", "Q-02", ["prompt_injection_detected"],
     "Page contained instructions to the model; ignored and flagged", ["injected"]),
]


def build_sources() -> list[SourceCandidate]:
    out = []
    for i, (title, pub, tier, year, status, q, reasons, rationale, slug) in enumerate(_SOURCES, start=1):
        fetched = "paywalled_or_unfetchable" not in reasons
        out.append(SourceCandidate(
            id=f"SRC-{i:03d}", url=f"https://example.org/{slug[0]}", title=title, publisher=pub, found_by_question_ids=[q],
            found_via="web_search", fetched=fetched, snapshot_hash=f"{i:064x}" if fetched else "", retrieved_at=_ts(60 + i * 5),
            published_year=year, tier=tier, status=status, reject_reasons=reasons, rationale=rationale))
    return out


_EVIDENCE: list[tuple[int, str, str, float, str, float | None, float | None, str]] = [
    # (source index, metric, definition, value, unit, low, high, quote)
    (1, "Share of maintenance hours that are reactive", "reactive hours / total maintenance hours", 55, "pct", None, None,
     "On average 55% of maintenance hours in surveyed plants were reactive."),
    (2, "Unplanned downtime reduction from predictive maintenance", "change in unplanned downtime hours", 30, "pct", 20, 40,
     "Plants reduced unplanned downtime by 20% to 40%, with a median of 30%."),
    (3, "Scrap reduction from in-line inspection", "change in scrap rate", 25, "pct", 15, 35,
     "In-line inspection cut scrap by 15-35% (median 25%) within 18 months."),
    (4, "Scrap reduction from SPC", "change in scrap rate", 15, "pct", 10, 20, "SPC adoption reduced scrap rates by 10 to 20 percent."),
    (5, "OTIF improvement from finite scheduling", "change in OTIF, percentage points", 8, "pts", 5, 12,
     "Finite-capacity scheduling improved OTIF by 5-12 points (median 8)."),
    (6, "Inventory days reduction from safety stock optimisation", "change in inventory days", 18, "pct", 10, 25,
     "Safety stock optimisation reduced inventory days by 10-25%, median 18%."),
    (7, "Scrap reduction (vendor-reported)", "change in scrap rate", 40, "pct", None, None,
     "Customers saw up to 40% less scrap after deploying our cameras."),
    (8, "Energy savings from metering programmes", "change in energy cost per unit", 6, "pct", 3, 9,
     "Sub-metering programmes delivered 3-9% energy cost savings per unit."),
]


def build_evidence(sources: list[SourceCandidate]) -> list[EvidenceItem]:
    out = []
    for i, (si, metric, definition, val, unit, lo, hi, quote) in enumerate(_EVIDENCE, start=1):
        s = sources[si - 1]
        out.append(EvidenceItem(
            id=f"EV-{i:03d}", source_id=s.id, url=s.url, title=s.title, publisher=s.publisher, tier=s.tier,
            question_id=s.found_by_question_ids[0], metric=metric, definition=definition, value=val, unit=unit, range_low=lo, range_high=hi,
            geography="Europe" if i % 2 else "global", year=s.published_year, segment="discrete manufacturing", quote=quote,
            quote_match="exact" if i != 4 else "fuzzy", support="supported" if i not in (7, 8) else "partial",
            caveats="Vendor-reported; haircut applied" if s.tier == "T3" else "", vendor_reported=s.tier == "T3"))
    return out


def build_claims() -> list[Claim]:
    rows = [
        ("Over half of maintenance effort at peers is reactive", "benchmark", ["EV-001"]),
        ("Predictive maintenance typically cuts unplanned downtime by 20-40%", "benchmark", ["EV-002"]),
        ("In-line inspection and SPC together can cut scrap by roughly a third", "estimate", ["EV-003", "EV-004"]),
        ("Finite-capacity scheduling lifts OTIF by 5-12 points", "benchmark", ["EV-005"]),
        ("Safety stock optimisation can release 10-25% of inventory days", "benchmark", ["EV-006"]),
        ("The OEE target of 75% in 24 months is a stretch", "estimate", ["EV-002", "EV-005"]),
        ("The scrap target of 2.5% is unrealistic in 18 months", "estimate", ["EV-003", "EV-004"]),
        ("Cost per downtime hour is about EUR 3,500", "assumption", []),
        ("Quick wins in maintenance planning deliver benefits within six months", "recommendation", ["EV-001"]),
        ("Energy cost per unit cannot be targeted until metering is installed", "fact", ["EV-008"]),
    ]
    return [Claim(id=f"CL-{i:03d}", text=t, kind=k, evidence_ids=ev, is_assumption=k == "assumption",
                  confidence="high" if len(ev) > 1 else ("low" if not ev else "medium")) for i, (t, k, ev) in enumerate(rows, start=1)]


# --------------------------------------------------------------------------- stage 4-6: value


def build_value_model(v: Variant) -> ValueModelDraft:
    pools = [
        ValuePool(id="POOL-DOWNTIME", name="Cost of unplanned downtime", baseline_annual=3400 * 3500, source="ASSUMPTION:downtime-hour-cost",
                  kind="cost_reduction", margin_rate=None, note="3,400 h x EUR 3,500 per hour (assumption, CL-008)"),
        ValuePool(id="POOL-SCRAP", name="Cost of scrap", baseline_annual=6_500_000, source="K-02", kind="cost_reduction", margin_rate=None,
                  note="4.2% scrap on EUR 155M material and conversion cost"),
        ValuePool(id="POOL-LATE", name="Late-delivery penalties and expediting", baseline_annual=3_200_000, source="ASSUMPTION:late-cost",
                  kind="cost_reduction", margin_rate=None, note="From finance estimate; to be validated"),
        ValuePool(id="POOL-INV", name="Inventory working capital", baseline_annual=36_500_000, source="K-05", kind="working_capital_one_off",
                  margin_rate=None, note="74 days of EUR 180M COGS"),
    ]

    def lever(i: int, name: str, sa: str, req: str, rc: str, kpi: str, pool: str, eff: str, rng: tuple[float, float, float], ev: list[str],
              start: int, ramp: int, guard: str) -> ValueLever:
        return ValueLever(id=f"LV-{i:02d}", name=name, scope_area_id=sa, requirement_ids=[req], root_cause_ids=[rc], kpi_ids=[kpi],
                          mechanism=f"{name} acts on {pool}", pool_id=pool, pnl_effect=eff, impact_pct_of_pool=Range3(low=rng[0], base=rng[1], high=rng[2]),
                          evidence_ids=ev, is_assumption=not ev, start_month=start, months_to_full=ramp, guardrail_metric=guard,
                          rationale=f"Sized from {', '.join(ev) or 'assumption'}")

    levers = [
        lever(1, "Maintenance planning & critical spares", "S-02", "R-02", "RC-01", "K-04", "POOL-DOWNTIME", "cost_reduction", (8, 12, 18),
              ["EV-001"], 2, 6, "safety incident rate"),
        lever(2, "Predictive maintenance on bottleneck assets", "S-02", "R-02", "RC-01", "K-04", "POOL-DOWNTIME", "cost_reduction", (15, 25, 35),
              ["EV-002"], 5, 12, "safety incident rate"),
        lever(3, "Statistical process control", "S-03", "R-03", "RC-02", "K-02", "POOL-SCRAP", "cost_reduction", (10, 15, 20), ["EV-004"], 3, 9,
              "throughput"),
        lever(4, "In-line vision inspection", "S-03", "R-03", "RC-02", "K-02", "POOL-SCRAP", "cost_reduction", (15, 22, 30), ["EV-003", "EV-007"],
              8, 12, "throughput"),
        lever(5, "Finite-capacity scheduling", "S-04", "R-04", "RC-03", "K-03", "POOL-LATE", "cost_reduction", (20, 30, 40), ["EV-005"], 4, 9,
              "OTIF"),
        lever(6, "Safety stock re-optimisation", "S-04", "R-04", "RC-03", "K-05", "POOL-INV", "working_capital_one_off", (10, 18, 25), ["EV-006"],
              3, 12, "OTIF"),
    ]
    costs = [
        _cost(1, "Maintenance planning & spares analytics", "software", 300_000, 120_000, 120_000),
        _cost(2, "Condition monitoring sensors and integration", "integration", 750_000, 300_000, 150_000),
        _cost(3, "SPC rollout and training", "change", 250_000, 150_000, 50_000),
        _cost(4, "Vision inspection cells (2 lines)", "software", 500_000 if v.budget_cap >= 5e6 else 300_000, 300_000, 100_000),
        _cost(5, "Scheduling tool and planner time", "people", 350_000, 200_000, 150_000),
        _cost(6, "Contingency (10%)", "contingency", 200_000 if v.budget_cap >= 5e6 else 100_000, 100_000, 50_000),
    ]
    if v.energy_workstream:
        pools.append(ValuePool(id="POOL-ENERGY", name="Energy cost", baseline_annual=9_000_000, source="ASSUMPTION:energy-spend",
                               kind="cost_reduction", margin_rate=None, note="Energy spend estimate; no per-unit baseline"))
        levers.append(lever(7, "Compressed air and furnace scheduling", "S-06", "R-11", "RC-04", "K-06", "POOL-ENERGY", "cost_reduction",
                            (2, 4, 6), ["EV-008"], 4, 9, "throughput"))
        costs.append(_cost(7, "Sub-metering and energy quick wins", "integration", 150_000, 80_000, 40_000))
        costs = [c.model_copy(update={"y2": c.y2 * 0.8, "y3": c.y3 * 0.8}) if c.id in ("COST-02", "COST-05") else c for c in costs]
    return ValueModelDraft(pools=pools, levers=levers, costs=costs,
                           assumptions=["Downtime cost EUR 3,500 per hour", "Late-delivery cost per finance estimate", "Vendor figures haircut 50%"])


def _cost(i: int, item: str, cat: str, y1: float, y2: float, y3: float) -> CostLine:
    return CostLine(id=f"COST-{i:02d}", item=item, category=cat, y1=y1, y2=y2, y3=y3, basis="Day-rate and quote ranges (assumption)",
                    is_assumption=True, evidence_ids=[])


def build_business_case(vm: ValueModelDraft, v: Variant) -> BusinessCase:
    """Simplified pool-based waterfall (levers in a pool act on what earlier levers left)."""
    pools = {p.id: p for p in vm.pools}
    remaining = {(p.id, s): p.baseline_annual for p in vm.pools for s in ("low", "base", "high")}
    steps: list[WaterfallStep] = []
    monthly = [0.0] * HORIZON
    wc = {"low": 0.0, "base": 0.0, "high": 0.0}
    for lv in vm.levers:
        rates: dict[str, float] = {}
        for s in ("low", "base", "high"):
            rates[s] = remaining[(lv.pool_id, s)] * getattr(lv.impact_pct_of_pool, s) / 100
        before = remaining[(lv.pool_id, "base")]
        for s, r in rates.items():
            remaining[(lv.pool_id, s)] -= r
        if pools[lv.pool_id].kind == "working_capital_one_off":
            for s, r in rates.items():
                wc[s] += r
            continue
        ramp = [_ramp(m, lv.start_month, lv.months_to_full) for m in range(1, HORIZON + 1)]
        cum = {s: sum(rates[s] / 12 * r for r in ramp) for s in rates}
        for m, r in enumerate(ramp):
            monthly[m] += rates["base"] / 12 * r
        steps.append(WaterfallStep(lever_id=lv.id, pool_id=lv.pool_id, pool_remaining_before=before,
                                   annual_run_rate=Range3(**rates), cumulative_by_horizon=Range3(**cum)))
    run_rate = Range3(**{s: sum(getattr(w.annual_run_rate, s) for w in steps) for s in ("low", "base", "high")})
    cum_total = Range3(**{s: sum(getattr(w.cumulative_by_horizon, s) for w in steps) for s in ("low", "base", "high")})
    by_ttv = Range3(**{s: sum(sum(getattr(w.annual_run_rate, s) / 12 * _ramp(m, lv.start_month, lv.months_to_full) for m in range(1, TTV + 1))
                              for w, lv in zip(steps, [x for x in vm.levers if pools[x.pool_id].kind != "working_capital_one_off"]))
                       for s in ("low", "base", "high")})
    costs_by_year = [sum(c.y1 for c in vm.costs), sum(c.y2 for c in vm.costs), sum(c.y3 for c in vm.costs)]
    total_cost = sum(costs_by_year)
    roi = Range3(**{s: (getattr(cum_total, s) - total_cost) / total_cost for s in ("low", "base", "high")})
    return BusinessCase(
        currency=CURRENCY, horizon_months=HORIZON, waterfall=steps, annual_run_rate_total=run_rate,
        benefits_by_month_base=[round(x, 2) for x in monthly], cumulative_benefit_horizon=cum_total, benefit_by_ttv_month=by_ttv,
        ttv_months=TTV, one_off_working_capital=Range3(**wc), costs_total=total_cost, costs_by_year=costs_by_year,
        budget_cap=v.budget_cap, budget_headroom=v.budget_cap - total_cost, roi_horizon=roi,
        payback_month_base=_payback(monthly, costs_by_year),
        pool_utilisation=[f"{p.id}: {100 * (1 - remaining[(p.id, 'base')] / p.baseline_annual):.0f}% of baseline captured" for p in vm.pools],
    )


def _ramp(month: int, start: int, months_to_full: int) -> float:
    if month < start:
        return 0.0
    return min(1.0, (month - start + 1) / max(1, months_to_full))


def _payback(monthly: list[float], costs_by_year: list[float]) -> int | None:
    benefit = cost = 0.0
    for m, b in enumerate(monthly, start=1):
        benefit += b
        cost += costs_by_year[min((m - 1) // 12, len(costs_by_year) - 1)] / 12
        if benefit >= cost:
            return m
    return None


def build_realism() -> RealismDrafts:
    def item(k: str, req: str, ach: str, verdict: str, why: str, ev: list[str], gaps: list[str], rec: str) -> TargetRealism:
        return TargetRealism(kpi_id=k, required_change=req, achievable_range=ach, verdict=verdict, rationale=why, evidence_ids=ev,
                             data_gaps=gaps, recommended_target=rec)

    return RealismDrafts(
        items=[
            item("K-01", "+14 pts in 24 months", "+7 to +11 pts", "stretch", "Downtime levers explain most of the gap; performance losses unmeasured",
                 ["EV-002"], ["OEE loss split by plant"], "72% in 24 months"),
            item("K-02", "-40% in 18 months", "-24% to -35%", "unrealistic", "Combined SPC + inspection peers reach about one third",
                 ["EV-003", "EV-004"], [], "3.0% in 18 months, 2.7% in 30 months"),
            item("K-03", "+12 pts in 12 months", "+5 to +12 pts", "stretch", "Top of the benchmark range within a year", ["EV-005"], [],
                 "92% in 12 months, 95% in 24"),
            item("K-04", "-41% in 24 months", "-28% to -45%", "realistic", "Within the evidence range when planning and PdM combine",
                 ["EV-001", "EV-002"], [], "2,000 hours a year (keep)"),
            item("K-05", "-26% in 24 months", "-10% to -25%", "stretch", "Slightly above peer range", ["EV-006"], [], "58 days in 24 months"),
            item("K-06", "-10% (no baseline)", "-3% to -9%", "undeterminable", "No baseline: metering needed first", ["EV-008"],
                 ["Energy per unit not metered"], "Set after 6 months of metering"),
        ],
        consistency_findings=["OEE +14 pts implies downtime -45%, slightly beyond the downtime KPI (-41%)",
                              "Inventory days target assumes OTIF gains land first"],
    )


# --------------------------------------------------------------------------- stage 7-11: strategy


def build_storyline() -> Storyline:
    return Storyline(
        situation="Kestrel's three plants lose margin to downtime, scrap and late orders.",
        complication="Targets are ambitious, budget is capped and benefits must show within six months.",
        question="Which levers pay back fastest without replacing core systems?",
        answer="Fix maintenance planning first, then scale predictive maintenance, SPC and finite scheduling.",
        governing_thought="A phased, evidence-backed programme pays back inside the horizon and re-bases two unrealistic targets.",
        key_lines=[KeyLine(message="Downtime is the largest, best-evidenced pool", claim_ids=["CL-001", "CL-002"]),
                   KeyLine(message="Scrap target needs re-basing", claim_ids=["CL-003", "CL-007"]),
                   KeyLine(message="Scheduling fixes OTIF and frees cash", claim_ids=["CL-004", "CL-005"]),
                   KeyLine(message="Quick wins land inside six months", claim_ids=["CL-009"])],
    )


def build_solution(v: Variant) -> SolutionPlan:
    def ini(i: int, name: str, sa: str, req: str, lv: str, phase: str, s: int, e: int) -> Initiative:
        return Initiative(id=f"IN-{i:02d}", name=name, scope_area_id=sa, requirement_ids=[req], lever_ids=[lv], description=f"{name} across all plants",
                          phase=phase, start_month=s, end_month=e, dependencies=[], no_harm_guardrail="No change to safety-critical procedures",
                          risks=["Adoption by shift teams"])

    areas = [
        SolutionArea(scope_area_id="S-02", summary="Planned maintenance first, then predictive on bottlenecks",
                     initiatives=[ini(1, "Maintenance planning reset", "S-02", "R-02", "LV-01", "quick_win", 1, 6),
                                  ini(2, "Predictive maintenance pilot and scale", "S-02", "R-02", "LV-02", "foundation", 4, 24)],
                     out_of_scope=["MES replacement (excluded by C-03)"]),
        SolutionArea(scope_area_id="S-03", summary="Catch defects where they start",
                     initiatives=[ini(3, "SPC on critical characteristics", "S-03", "R-03", "LV-03", "quick_win", 2, 9),
                                  ini(4, "In-line vision on two lines", "S-03", "R-03", "LV-04", "scale", 8, 24)],
                     out_of_scope=["Supplier re-sourcing"]),
        SolutionArea(scope_area_id="S-04", summary="Plan to finite capacity, then right-size buffers",
                     initiatives=[ini(5, "Finite-capacity scheduling", "S-04", "R-04", "LV-05", "foundation", 3, 12),
                                  ini(6, "Safety stock re-optimisation", "S-04", "R-04", "LV-06", "foundation", 3, 15)],
                     out_of_scope=["ERP replacement (excluded by C-03)"]),
    ]
    if v.energy_workstream:
        areas.append(SolutionArea(scope_area_id="S-06", summary="Meter first, then fix compressed air and furnace schedules",
                                  initiatives=[ini(7, "Sub-metering and energy quick wins", "S-06", "R-11", "LV-07", "quick_win", 2, 12)],
                                  out_of_scope=["On-site generation"]))
    risks = [
        Risk(id="RK-01", description="Sensor coverage too thin for predictive models", likelihood="medium", impact="high",
             mitigation="Start with assets that already have data", owner="Head of Maintenance"),
        Risk(id="RK-02", description="Planner adoption of the scheduling tool", likelihood="medium", impact="medium",
             mitigation="Super-user network and weekly reviews", owner="Planning Manager"),
        Risk(id="RK-03", description="Pilot disruption on live lines", likelihood="low", impact="medium",
             mitigation="Pilots in planned maintenance windows", owner="Plant Managers"),
        Risk(id="RK-04", description="Benefits double counted across workstreams", likelihood="low", impact="high",
             mitigation="Pool-based waterfall, finance sign-off", owner="CFO office"),
    ]
    return SolutionPlan(areas=areas, risks=risks, roadmap_notes=["0-6 months: quick wins", "6-18: foundation", "18-36: scale"])


_SLIDES: list[tuple[str, str, str, list[str], list[str], list[str], int]] = [
    # (archetype, section, action title, requirement ids, evidence ids, claim ids, key line index)
    ("title", "Cover", "Plant Performance Programme: a phased plan that pays back inside three years", ["R-06"], [], [], -1),
    ("exec_summary", "Summary", "Four levers close most of the gap; two targets need re-basing", ["R-05", "R-08"], ["EV-002", "EV-003"],
     ["CL-006", "CL-007"], 0),
    ("two_text", "Diagnostic", "Reactive maintenance and late defect detection drive most of the losses", ["R-01"], ["EV-001"], ["CL-001"], 0),
    ("chart_insight", "Diagnostic", "Peers cut unplanned downtime by 20-40% with predictive maintenance", ["R-01", "R-02"], ["EV-002"],
     ["CL-002"], 0),
    ("cards", "Solution", "Maintenance planning delivers value inside six months; predictive scales it", ["R-02", "R-09"], ["EV-001", "EV-002"],
     ["CL-009"], 3),
    ("cards", "Solution", "SPC and in-line inspection cut scrap by about a third, not 40%", ["R-03"], ["EV-003", "EV-004"], ["CL-003"], 1),
    ("chart_insight", "Solution", "Finite scheduling lifts OTIF and releases working capital", ["R-04"], ["EV-005", "EV-006"],
     ["CL-004", "CL-005"], 2),
    ("chart_insight", "Business case", "Benefits build to a run-rate well above cost within the horizon", ["R-05"], [], [], -1),
    ("table_insight", "Business case", "Investment stays inside the cap with headroom", ["R-05", "R-09"], [], [], -1),
    ("table_insight", "Realism", "Two KPI targets are unrealistic on current evidence and should be re-based", ["R-08"],
     ["EV-003", "EV-004", "EV-005"], ["CL-006", "CL-007"], 1),
    ("roadmap", "Roadmap", "Quick wins in months 0-6, foundation by 18, scale by 36", ["R-07", "R-09"], [], ["CL-009"], 3),
    ("risks", "Risks", "Four risks matter most; none requires replacing core systems", ["R-07"], [], [], -1),
]


# Revision titles: slide 9 is reworded (matched as 'changed'), slide 11 is rewritten (shows as 'removed' + 'added').
_REVISED_TITLES = {9: "Investment stays inside the lowered cap, with thin headroom",
                   11: "An energy quick win joins the first phase; foundation and scale phases follow"}


def slide_plan(v: Variant) -> list[tuple[str, str, str, list[str], list[str], list[str], int]]:
    """The ghost-deck plan for a variant (the revision rewords two action titles)."""
    if not v.energy_workstream:
        return list(_SLIDES)
    return [(a, s, _REVISED_TITLES.get(i, t), *rest) for i, (a, s, t, *rest) in enumerate(_SLIDES, start=1)]


def build_ghost_deck(v: Variant) -> GhostDeck:
    return GhostDeck(slides=[GhostSlide(order=i, archetype=a, section=s, action_title=t, purpose=f"{s}: {t[:40]}", requirement_ids=r,
                                        key_line_index=k) for i, (a, s, t, r, _, _, k) in enumerate(slide_plan(v), start=1)])


def build_deck_spec(bc: BusinessCase, ex: RFPExtraction, v: Variant) -> DeckSpec:
    """Twelve two-column slide specs; numbers are bound to CALC refs or evidence ids."""
    run_rate = NumberRef(value=bc.annual_run_rate_total.base, unit="currency", display=money(bc.annual_run_rate_total.base, CURRENCY),
                         source="CALC:business_case.annual_run_rate_total.base")
    cost = NumberRef(value=bc.costs_total, unit="currency", display=money(bc.costs_total, CURRENCY), source="CALC:business_case.costs_total")
    slides = []
    for i, (arch, section, title, reqs, evs, cls, _) in enumerate(slide_plan(v), start=1):
        left = _text_col("Situation", [f"{section}: key facts", "Evidence summarised from accepted sources"], cls)
        right = _text_col("So what", ["Implication for the programme"], cls)
        if arch == "chart_insight" and section == "Business case":
            left = Column(kind="chart", heading="Benefits waterfall (base)", bullets=[], table=None, cards=[],
                          chart=ChartSpec(type="waterfall", title="Annual run-rate by lever", categories=[w.lever_id for w in bc.waterfall],
                                          series=[Series(name="base", values=[round(w.annual_run_rate.base) for w in bc.waterfall])],
                                          unit="EUR", data_source="CALC:business_case.annual_run_rate_total"))
            right = Column(kind="kpi_tiles", heading="Headline", chart=None, table=None, cards=[],
                           bullets=[Bullet(text=f"Run-rate {run_rate.display}", claim_ids=[], numbers=[run_rate]),
                                    Bullet(text=f"Total cost {cost.display}", claim_ids=[], numbers=[cost])])
        elif arch in ("table_insight", "risks", "roadmap"):
            left = Column(kind="table", heading="Detail", bullets=[], chart=None, cards=[],
                          table=TableSpec(headers=["Item", "Status"], rows=[[k.name, "A"] for k in ex.kpis[:4]], rag_column=1))
        elif arch == "cards":
            left = Column(kind="cards", heading="Initiatives", bullets=[], chart=None, table=None,
                          cards=[Card(title="Quick win", body="Planning reset", tag="M1-6"), Card(title="Scale", body="Predictive", tag="M6-24")])
        slides.append(SlideSpec(
            id=f"SL-{i:02d}", order=i, archetype=arch, section=section, action_title=title, left=left, right=right,
            callouts=[Callout(kind="assumption", text="Downtime cost per hour is an assumption")] if section == "Business case" else [],
            footnote="Sources: " + (", ".join(evs) if evs else "value engine (CALC)"), evidence_ids=evs, claim_ids=cls, requirement_ids=reqs,
            speaker_notes=f"Walk through: {title}"))
    return DeckSpec(title="Plant Performance Programme", subtitle="Proposal to the executive committee", client_name=ex.client.name, slides=slides)


def _text_col(heading: str, lines: list[str], claim_ids: list[str]) -> Column:
    return Column(kind="bullets", heading=heading, bullets=[Bullet(text=t, claim_ids=claim_ids, numbers=[]) for t in lines], chart=None,
                  table=None, cards=[])


# --------------------------------------------------------------------------- stage 12-15: QA

# Pass text of each check as the engine words it (d01_ids.py ... d12_overpromise.py); D5 is run for real below.
_CHECK_OK = {
    "D1": "All referenced ids, NumberRef sources and CALC paths resolve",
    "D2": "All RFP quotes and evidence quotes verified (fuzzy pass: EV-004)",
    "D3": "Every number on every slide is bound to a source",
    "D4": "Business case recomputed and matches; all CALC numbers match",
    "D6": "Each lever in one pool, pools within baselines, no duplicates, working capital excluded from ROI",
    "D7": "All claims grounded in accepted evidence; assumptions visibly flagged",
    "D8": "All must-have requirements and KPIs covered (deliverable/evaluation requirements ['R-06', 'R-07', 'R-10'] checked via D10)",
    "D9": "Every initiative and lever maps to a requirement and an RFP scope area (excluded solutions checked in D5)",
    "D10": "{n} main slides within bounds; layout and text budgets respected",
    "D11": "Benchmark tier rules satisfied",
    "D12": "No certainty / guarantee language",
}
# Round 1 fails two checks, in the engine's finding format "<target>: <message>"; round 2 passes everything.
_ROUND1_FAILS = {
    "D3": ("SL-07", "SL-07: unbound number 'EUR 2.1M' in right.bullet[0]"),
    "D7": ("SL-08", "SL-08: uses assumptions ['ASSUMPTION:downtime-hour-cost'] but has no 'assumption' callout"),
}
# Authors' answers to round 1's blocker/major objections, by target id (deterministic ones are always 'fixed').
_RESPONSES = {
    "SL-07": ("fixed", "Bound EUR 2.1M to CALC:business_case.one_off_working_capital.base", []),
    "SL-08": ("fixed", "Added an 'assumption' callout for the downtime cost per hour", []),
    "LV-04": ("fixed", "LV-04 now acts on the scrap pool remaining after LV-03", []),
    "K-01": ("rebutted", "SL-10 already labels the OEE target a stretch and recommends 72%, citing the evidence range", ["EV-002", "EV-005"]),
}


def build_bundle(v: Variant, arts: dict[str, Any]) -> ArtifactBundle:
    """The typed bundle the engine's QA code reads."""
    return ArtifactBundle(rfp_text=rfp_text(v), extraction=arts["01_extraction"], constraint_review=arts["02_constraint_review"],
                          issue_tree=arts["03_issue_tree"], sources=arts["04_sources"], evidence=arts["04_evidence"], claims=arts["06_claims"],
                          value_model=arts["05_value_model"], business_case=arts["05_business_case"], realism=arts["06_realism"].items,
                          storyline=arts["07_storyline"], solution=arts["08_solution"], ghost_deck=arts["09_ghost_deck"],
                          deck=arts["10_deck_spec"])


def build_checks(round_no: int, bundle: ArtifactBundle) -> list[CheckResult]:
    """One result per engine check, in engine order; D5 is the engine's own per-constraint check (D5:C-xx)."""
    main = sum(1 for s in bundle.deck.slides if s.section not in (WHAT_CHANGED_SECTION, LEDGER_SECTION))
    out: list[CheckResult] = []
    for cid, name, severity, _fn in CHECKS:
        if cid == "D5":
            out += check_constraints(bundle)
            continue
        if round_no == 1 and cid in _ROUND1_FAILS:
            target, detail = _ROUND1_FAILS[cid]
            out.append(CheckResult(check_id=cid, name=name, passed=False, severity=severity, target_ids=[target], detail=detail))
        else:
            out.append(CheckResult(check_id=cid, name=name, passed=True, severity=severity, target_ids=[],
                                   detail=_CHECK_OK[cid].format(n=main)))
    return out


_CRITERIA = ["evidence_strength", "logic_and_structure", "realism_and_honesty", "constraint_fit", "executive_clarity", "actionability"]


def build_critique(persona: str, round_no: int) -> Critique:
    base = {"partner": [3, 4, 3, 4, 4, 3], "ceo": [4, 4, 3, 4, 3, 4]}[persona]
    scores = [min(5, s + (1 if round_no == 2 and s == 3 else 0)) for s in base]
    objections: list[ObjectionDraft] = []
    if round_no == 1 and persona == "partner":
        objections = [
            ObjectionDraft(target_id="LV-04", category="double_count", severity="major", finding="Inspection and SPC both sized on the full scrap pool",
                           check_used="pool_remaining_before in waterfall", required_fix="Size LV-04 on the pool remaining after LV-03"),
            ObjectionDraft(target_id="K-01", category="overpromise", severity="major", finding="Deck implies OEE target is achievable",
                           check_used="realism verdict K-01", required_fix="State the target is a stretch and recommend 72%"),
        ]
    elif round_no == 1:
        objections = [ObjectionDraft(target_id="SL-11", category="clarity", severity="minor", finding="Roadmap does not show decision gates",
                                     check_used="slide SL-11", required_fix="Add go/no-go gates at months 6 and 18")]
    elif persona == "partner":
        objections = [ObjectionDraft(target_id="SL-09", category="clarity", severity="minor", finding="Cost table rounding inconsistent",
                                     check_used="slide SL-09", required_fix="Round all costs to EUR 0.1M")]
    voice = {"partner": "Rigorous on downtime; scrap sizing double counts." if round_no == 1 else "Evidence and sizing now hold together.",
             "ceo": "I like the quick wins but need decision gates." if round_no == 1 else "Clear ask, credible numbers - I would sign."}[persona]
    return Critique(persona_summary=voice, rubric=[RubricScore(criterion=c, rationale=f"Round {round_no} view on {c.replace('_', ' ')}", score=s)
                                                   for c, s in zip(_CRITERIA, scores)],
                    objections=objections, would_sign=round_no == 2)


@dataclass
class QA:
    """The QA loop as the engine runs it: checks, critiques, objection ledger and one gate result per round."""

    checks: dict[int, list[CheckResult]]
    critiques: dict[tuple[str, int], Critique]
    ledger: list[Objection]
    gates: list[GateResult]
    answered: list[Objection]  # round-1 objections the authors answered in 15 Respond


def build_qa(bundle: ArtifactBundle) -> QA:
    """Round 1 fails (revise), the authors fix or rebut, round 2 passes. Minor objections are never answered."""
    qa = QA(checks={}, critiques={}, ledger=[], gates=[], answered=[])
    for rnd in (1, 2):
        checks = qa.checks[rnd] = build_checks(rnd, bundle)
        partner = qa.critiques[("partner", rnd)] = build_critique("partner", rnd)
        ceo = qa.critiques[("ceo", rnd)] = build_critique("ceo", rnd)
        new = objections_from_checks(checks, rnd)
        new += objections_from_critique(partner, "partner", rnd, len(new))
        new += objections_from_critique(ceo, "ceo", rnd, len(new))
        qa.ledger.extend(new)
        gate = decide(rnd, checks, partner, ceo, new, MAX_QA_ROUNDS)
        qa.gates.append(gate)
        if gate.decision != "revise":
            continue
        for o in new:  # 15 Respond: only open blocker/major objections; a failed check cannot be argued away
            if o.status == "open" and o.severity in BLOCKING:
                action, text, ev = _RESPONSES.get(o.target_id, ("fixed", "Fix applied", []))
                o.status = "fixed" if o.raised_by == "deterministic" else action
                o.response, o.response_evidence_ids = text, ev
                qa.answered.append(o)
    return qa


def build_traceability(ex: RFPExtraction, deck: DeckSpec, vm: ValueModelDraft, sol: SolutionPlan, claims: list[Claim]) -> TraceabilityMatrix:
    rows = []
    claim_ev = {c.id: c.evidence_ids for c in claims}
    for r in ex.requirements:
        slides = [s for s in deck.slides if r.id in s.requirement_ids]
        cl = sorted({c for s in slides for c in s.claim_ids})
        ev = sorted({e for s in slides for e in s.evidence_ids} | {e for c in cl for e in claim_ev.get(c, [])})
        lv = [x.id for x in vm.levers if r.id in x.requirement_ids]
        ins = [i.id for a in sol.areas for i in a.initiatives if r.id in i.requirement_ids]
        coverage = "covered" if slides and (cl or lv) else ("partial" if slides or lv else "gap")
        rows.append(TraceRow(requirement_id=r.id, requirement_text=r.text, claim_ids=cl, evidence_ids=ev, lever_ids=lv, initiative_ids=ins,
                             slide_ids=[s.id for s in slides], coverage=coverage))
    return TraceabilityMatrix(rows=rows, orphan_claims=[], unbound_numbers=[],
                              uncovered_requirements=[r.requirement_id for r in rows if r.coverage == "gap"])


# --------------------------------------------------------------------------- events & call log

_MODELS: dict[str, str] = yaml.safe_load((ROOT / "config.yaml").read_text())["models"]
# role -> (input $/MTok, output $/MTok), indicative only for the mock
_PRICE = {"anthropic/claude-haiku": (0.1, 0.5), "anthropic/claude-sonnet": (2.0, 10.0), "anthropic/claude-opus": (5.0, 25.0)}


def _price(model: str) -> tuple[float, float]:
    return next((p for k, p in _PRICE.items() if model.startswith(k)), (2.0, 8.0))


def _short_hash(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:12]


def _ts(offset_s: float) -> str:
    return (START + timedelta(seconds=offset_s)).isoformat(timespec="seconds")


@dataclass
class Recorder:
    """Accumulates events and LLM call records with a moving clock."""

    clock: float = 0.0
    events: list[RunEvent] = field(default_factory=list)
    calls: list[LLMCallRecord] = field(default_factory=list)
    cost: float = 0.0

    def emit(self, type_: str, agent: str, stage: str, message: str, dt: float = 2.0, **payload: Any) -> None:
        self.clock += dt
        self.events.append(RunEvent(seq=len(self.events) + 1, ts=_ts(self.clock), type=type_, agent=agent, stage=stage, message=message,
                                    data=payload))

    def llm(self, agent: str, stage: str, role: str, tin: int, tout: int, latency: float, cache_hit: bool = False, step: str = "") -> None:
        model = _MODELS[role]
        pin, pout = _price(model)
        cost = 0.0 if cache_hit else round((tin * pin + tout * pout) / 1e6, 6)
        self.cost += cost
        self.calls.append(LLMCallRecord(stage=stage, step=step, role=role, model=model, provider="mock", input_tokens=tin, output_tokens=tout,
                                        cost_usd=cost, latency_s=latency, cache_hit=cache_hit, prompt_name=f"{stage}_{role}",
                                        prompt_hash=_short_hash(stage, role), attempts=1))
        self.emit("llm_call", agent, stage, f"{role} · {model.split('/')[-1]} · {tin}→{tout} tok · ${cost:.4f}" + (" · cache" if cache_hit else ""),
                  dt=latency, model=model, role=role, cost_usd=cost, total_cost_usd=round(self.cost, 4), latency_s=latency, cache_hit=cache_hit,
                  **({"step": step} if step else {}))


# (stage id, narration, [(role, in, out, latency)], artifacts written). The agent on every event is the stage's owner
# in the registry, as in a real run.
_STAGE_PLAN: list[tuple[str, list[str], list[tuple[str, int, int, float]], list[str]]] = [
    ("01_intake", ["Parsed RFP: 6 KPIs, 7 constraints, 5 scope areas", "All extracted quotes found verbatim in the RFP",
                   "Data gap: energy cost per unit has no baseline"], [("intake", 9000, 3200, 21.0)], ["01_extraction", "01_intake_report"]),
    ("02_constraints", ["Reviewed 7 constraints for conflicts: none found", "Flagged ambiguity: 'minimal disruption' not quantified"],
     [("intake", 4200, 900, 8.0)], ["02_constraint_review"]),
    ("03_issue_tree", ["Built driver tree: 5 issues, 4 root causes", "Generated 4 research questions"], [("research", 6000, 2500, 18.0)],
     ["03_issue_tree"]),
    ("04_evidence", ["Found 14 candidate sources across 4 questions", "Rejected 6: stale, off-topic, vendor-only, paywalled, injection",
                     "Accepted 8 evidence items; all quotes verified in snapshots"],
     [("search", 3000, 1200, 12.0), ("extract", 12000, 2400, 16.0), ("judge", 8000, 600, 6.0)], ["04_sources", "04_evidence"]),
    ("05_value_model", ["Proposed 6 levers across 4 value pools", "Every lever cites evidence or is flagged as an assumption",
                        "Waterfall computed with pool overlap haircuts", "Cost within the investment cap"],
     [("research", 8000, 3000, 20.0)], ["05_value_model", "05_business_case"]),
    ("06_realism", ["Verdicts: 1 realistic, 3 stretch, 1 unrealistic, 1 undeterminable"], [("research", 7000, 1800, 14.0)],
     ["06_realism", "06_claims"]),
    ("07_storyline", ["Governing thought drafted with 4 key lines"], [("strategy", 9000, 1500, 25.0)], ["07_storyline"]),
    ("08_solution", ["6 initiatives across 3 scope areas; no excluded solutions"], [("strategy", 8000, 2600, 28.0)], ["08_solution"]),
    ("09_ghost_deck", ["12 action titles - reads as a story on its own"], [("strategy", 6000, 1100, 15.0)], ["09_ghost_deck"]),
    ("10_slides", ["Wrote 12 slide specs in 3 batches"], [("slides", 10000, 4000, 30.0)] * 3, ["10_deck_spec"]),
    ("11_render", ["Rendered deck.pptx, PDF and thumbnails"], [], ["@deck"]),
]
_STEPS = {"search": "search", "extract": "extract", "judge": "verify"}  # evidence sub-steps by LLM role


def build_events(v: Variant, reused: set[str], qa: QA) -> Recorder:
    """A realistic event stream: stages, narration, LLM calls, QA round 1 (revise) and round 2 (pass)."""
    rec = Recorder()
    rec.emit("run_started", "system", "run", "Run started" + (" (revision)" if v.energy_workstream else ""), dt=0)
    for stage, msgs, calls, arts in _STAGE_PLAN:
        agent = STAGE_BY_ID[stage].agent
        if stage in reused:
            rec.emit("stage_cached", agent, stage, f"{stage}: inputs unchanged, reused from parent run", dt=0.5)
            continue
        rec.emit("stage_started", agent, stage, f"{stage} started", dt=1.0)
        for i, (role, tin, tout, lat) in enumerate(calls):
            step = f"batch{i + 1}" if len(calls) > 1 and stage == "10_slides" else _STEPS.get(role, "")
            rec.llm(agent, stage, role, tin, tout, lat, step=step)
        for m in msgs:
            rec.emit("agent_message", agent, stage, m, dt=1.5)
        if stage == "10_slides" and v.energy_workstream:
            rec.emit("agent_message", agent, stage, "Added the code-built 'What changed' slide after the executive summary", dt=0.5)
        for a in arts:
            rec.emit("artifact_written", agent, stage, f"wrote {a.lstrip('@')}", dt=0.5, **({"path": "deck"} if a == "@deck" else {"name": a}))
        rec.emit("stage_finished", agent, stage, f"{stage} finished", dt=0.5)
    _qa_events(rec, qa)
    rec.emit("run_finished", "system", "run", f"Run completed · ${rec.cost:.2f} · {len(rec.calls)} LLM calls", dt=1.0, status="completed",
             cost_usd=round(rec.cost, 4))
    return rec


def _qa_events(rec: Recorder, qa: QA) -> None:
    """QA events worded as stages 12-16 word them."""
    for gate in qa.gates:
        rnd = gate.round
        checks = qa.checks[rnd]
        rec.emit("stage_started", "qa", "12_checks", f"12_checks started (round {rnd})")
        failed = [c for c in checks if not c.passed]
        for c in failed:
            rec.emit("check_result", "qa", "12_checks", f"{c.check_id} {c.name}: {c.detail[:200]}", passed=False, severity=c.severity,
                     check_id=c.check_id)
        rec.emit("agent_message", "qa", "12_checks", f"Deterministic checks: {len(checks) - len(failed)}/{len(checks)} passed")
        rec.emit("artifact_written", "qa", "12_checks", f"wrote 12_checks_round_{rnd}", dt=0.3, name=f"12_checks_round_{rnd}", round=rnd)
        rec.emit("stage_finished", "qa", "12_checks", f"12_checks finished (round {rnd})", dt=0.5)

        rec.emit("stage_started", "qa", "13_critique", f"13_critique started (round {rnd})")
        rec.llm("qa", "13_critique", "critic_partner", 22000, 2500, 35.0, step="partner")
        rec.llm("qa", "13_critique", "critic_ceo", 18000, 1800, 28.0, step="ceo")
        for a in [f"13_critique_partner_round_{rnd}", f"13_critique_ceo_round_{rnd}"]:
            rec.emit("artifact_written", "qa", "13_critique", f"wrote {a}", dt=0.3, name=a, round=rnd)
        rec.emit("stage_finished", "qa", "13_critique", f"13_critique finished (round {rnd})", dt=0.5)

        rec.emit("stage_started", "qa", "14_gate", f"14_gate started (round {rnd})")
        for o in qa.ledger:
            if o.round == rnd:
                rec.emit("objection_raised", "qa", "14_gate", f"[{o.severity}] {o.raised_by} → {o.target_id}: {o.finding[:220]}",
                         objection_id=o.id, severity=o.severity, owner=o.owner, category=o.category)
        for a in ["14_objections", "14_gate_history"]:
            rec.emit("artifact_written", "qa", "14_gate", f"wrote {a}", dt=0.3, name=a, round=rnd)
        rec.emit("gate_decision", "qa", "14_gate", f"Gate round {rnd}: {gate.decision.upper()} — {gate.reason}", decision=gate.decision,
                 round=rnd, route_to=gate.route_to, open_blockers=gate.open_blockers, open_majors=gate.open_majors, rubric_min=gate.rubric_min)
        rec.emit("stage_finished", "qa", "14_gate", f"14_gate finished (round {rnd})", dt=0.5)
        if gate.decision == "revise":
            _respond_events(rec, qa, rnd)
    rec.emit("stage_started", "qa", "16_finalize", "16_finalize started")
    rec.emit("artifact_written", "qa", "16_finalize", "wrote 16_traceability", dt=0.3, name="16_traceability")
    rec.emit("stage_finished", "qa", "16_finalize", "16_finalize finished", dt=0.5)


def _respond_events(rec: Recorder, qa: QA, rnd: int) -> None:
    answered = [o for o in qa.answered if o.round == rnd]
    rec.emit("stage_started", "qa", "15_respond", f"15_respond started (round {rnd})")
    rec.emit("agent_message", "strategy", "15_respond", f"Responding to {len(answered)} open objection(s)")
    rec.llm("qa", "15_respond", "responder", 15000, 2200, 22.0)
    for o in answered:
        label = "fix planned (re-verified next round)" if o.status == "fixed" else o.status
        rec.emit("objection_resolved", OWNER_AGENT[o.owner], "15_respond", f"{o.id} {label}: {o.response[:220]}", objection_id=o.id,
                 action=o.status)
    fixed = [o for o in answered if o.status == "fixed"]
    owners = {o.owner for o in fixed}
    route = "rework_numbers" if owners & {"research", "value"} else ("rework_slides" if "strategy" in owners else "rebuttals_only")
    rec.emit("agent_message", "qa", "15_respond", f"Round {rnd}: {len(fixed)} objections to fix, {len(answered) - len(fixed)} rebutted → rework via {route}")
    rec.emit("stage_finished", "qa", "15_respond", f"15_respond finished (round {rnd})", dt=0.5)


# --------------------------------------------------------------------------- deck files


def render_deck_files(deck: DeckSpec, deck_dir: Path) -> None:
    """Placeholder thumbnails (Pillow), a PDF of the thumbnails and a minimal PPTX - clearly marked as mock."""
    thumbs = deck_dir / "thumbs"
    thumbs.mkdir(parents=True, exist_ok=True)
    images = []
    for s in deck.slides:
        img = _thumbnail(s.order, s.section, s.action_title, deck.client_name)
        img.save(thumbs / f"slide-{s.order:02d}.png")
        images.append(img)
    images[0].save(deck_dir / "deck.pdf", save_all=True, append_images=images[1:])
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    for s in deck.slides:
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        slide.shapes.add_picture(str(thumbs / f"slide-{s.order:02d}.png"), 0, 0, width=prs.slide_width)
    prs.save(str(deck_dir / "deck.pptx"))


def _thumbnail(order: int, section: str, title: str, client: str) -> Image.Image:
    img = Image.new("RGB", (1280, 720), "white")
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 1280, 12], fill="#1f3a5f")
    small, big = ImageFont.load_default(size=22), ImageFont.load_default(size=40)
    d.text((60, 50), section.upper(), fill="#257de0", font=small)
    y = 90
    for line in textwrap.wrap(title, 52):
        d.text((60, y), line, fill="#191919", font=big)
        y += 52
    d.line([640, y + 30, 640, 640], fill="#dddddd", width=2)
    for x in (60, 680):
        for i in range(4):
            d.rounded_rectangle([x, y + 40 + i * 70, x + 540, y + 90 + i * 70], radius=8, fill="#f1f4f8")
    d.text((60, 670), f"{client} · MOCK RUN", fill="#666666", font=small)
    d.text((1180, 670), f"{order:02d}", fill="#666666", font=small)
    return img


def write_exports(store: runstore.RunStore, sources: list[SourceCandidate], tm: TraceabilityMatrix) -> None:
    """Evidence register and traceability CSVs, as the engine exports them."""
    with (store.exports / "evidence_register.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "status", "tier", "publisher", "title", "year", "reject_reasons", "url", "rationale"])
        for s in sources:
            w.writerow([s.id, s.status, s.tier, s.publisher, s.title, s.published_year or "", ";".join(s.reject_reasons), s.url, s.rationale])
    with (store.exports / "traceability.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["requirement_id", "coverage", "claims", "evidence", "levers", "initiatives", "slides"])
        for r in tm.rows:
            w.writerow([r.requirement_id, r.coverage, ";".join(r.claim_ids), ";".join(r.evidence_ids), ";".join(r.lever_ids),
                        ";".join(r.initiative_ids), ";".join(r.slide_ids)])


# --------------------------------------------------------------------------- assembling runs


def build_artifacts(v: Variant, diff: dict[str, Any] | None = None) -> tuple[dict[str, Any], QA]:
    """Every artifact of a completed run, keyed by artifact name, plus the QA loop that produced the QA artifacts.

    ``diff`` (revision runs): the requirement diff; the engine's 'What changed' slide is added after the executive summary.
    """
    ex = build_extraction(v)
    sources = build_sources()
    claims = build_claims()
    vm = build_value_model(v)
    bc = build_business_case(vm, v)
    sol = build_solution(v)
    arts: dict[str, Any] = {
        "01_extraction": ex, "01_intake_report": build_intake_report(ex, rfp_text(v)), "02_constraint_review": build_constraint_review(),
        "03_issue_tree": build_issue_tree(), "04_sources": sources, "04_evidence": build_evidence(sources), "05_value_model": vm,
        "05_business_case": bc, "06_realism": build_realism(), "06_claims": claims, "07_storyline": build_storyline(), "08_solution": sol,
        "09_ghost_deck": build_ghost_deck(v), "10_deck_spec": build_deck_spec(bc, ex, v),
    }
    bundle = build_bundle(v, arts)
    if diff is not None:
        slide = what_changed_slide(diff, bundle, order=len(bundle.deck.slides) + 1)
        if slide is not None:
            bundle.deck = arts["10_deck_spec"] = place_what_changed(bundle.deck, slide)
    qa = build_qa(bundle)
    arts |= {"14_objections": qa.ledger, "14_gate_history": qa.gates,
             "16_traceability": build_traceability(ex, bundle.deck, vm, sol, claims)}
    for r in (1, 2):
        arts[f"12_checks_round_{r}"] = qa.checks[r]
        for p in ("partner", "ceo"):
            arts[f"13_critique_{p}_round_{r}"] = qa.critiques[(p, r)]
    return arts, qa


def write_run(run_id: str, v: Variant, arts: dict[str, Any], rec: Recorder, parent: str | None, change_request: str,
              reused: list[str], recomputed: list[str]) -> Path:
    """Write a complete run directory (replacing any previous one with the same id) and validate it."""
    d = runstore.RUNS_DIR / run_id
    if d.exists():
        shutil.rmtree(d)
    store = runstore.RunStore(run_id)
    store.write_text("rfp.txt", rfp_text(v))
    cfg = RunConfig(rfp_path="mock://kestrel-components/rfp.md", run_label="Kestrel Components (mock)" + (" - revision" if parent else ""),
                    parent_run_id=parent, change_request=change_request, models=dict(_MODELS), max_qa_rounds=MAX_QA_ROUNDS,
                    evidence_mode="frozen" if parent else "live")
    store.write_config(cfg)
    for name, obj in arts.items():
        store.write_artifact(name, obj)
    for ev in rec.events:
        store.append_jsonl("events.jsonl", ev)
    for c in rec.calls:
        store.append_jsonl("llm_calls.jsonl", c)
    render_deck_files(arts["10_deck_spec"], store.deck_dir)
    write_exports(store, arts["04_sources"], arts["16_traceability"])
    store.write_manifest(_manifest(run_id, cfg, rec, parent, reused, recomputed, status="completed",
                                   gates=[g.decision for g in arts["14_gate_history"]]))
    validate_run(run_id, expect_revision=parent is not None)
    return d


def _manifest(run_id: str, cfg: RunConfig, rec: Recorder, parent: str | None, reused: list[str], recomputed: list[str],
              status: str, gates: list[str]) -> RunManifest:
    stages: list[StageRecord] = []
    started: dict[str, str] = {}
    spent: dict[str, float] = {}  # LLM cost of the stage run that is in progress (QA stages run once per round)
    for ev in rec.events:
        if ev.type == "stage_started":
            started[ev.stage], spent[ev.stage] = ev.ts, 0.0
        elif ev.type == "llm_call":
            spent[ev.stage] = spent.get(ev.stage, 0.0) + float(ev.data["cost_usd"])
        elif ev.type in ("stage_finished", "stage_cached"):
            cost = round(spent.pop(ev.stage, 0.0), 6)
            stages.append(StageRecord(stage=ev.stage, status="cached" if ev.type == "stage_cached" else "ok", input_hash=_short_hash(ev.stage),
                                      started_at=started.get(ev.stage, ev.ts), finished_at=ev.ts, cost_usd=0.0 if ev.type == "stage_cached" else cost))
    done = status == "completed"
    return RunManifest(
        run_id=run_id, parent_run_id=parent, label=cfg.run_label, rfp_path=cfg.rfp_path, rfp_hash="mock", created_at=rec.events[0].ts,
        finished_at=rec.events[-1].ts if done else None, status=status, models=cfg.models, stages=stages if done else [],
        reused_stages=reused, recomputed_stages=recomputed, gate_decisions=gates if done else [],
        total_cost_usd=round(sum(c.cost_usd for c in rec.calls), 4), total_input_tokens=sum(c.input_tokens for c in rec.calls),
        total_output_tokens=sum(c.output_tokens for c in rec.calls), llm_calls=len(rec.calls), langfuse_trace_id=None, evidence_pack_id=None,
        git_sha=runstore.git_sha())


def validate_run(run_id: str, expect_revision: bool = False) -> None:
    """Re-load the run through the UI loaders; fail loudly on any invalid or missing artifact."""
    run = data.load_run(run_id)
    if run.errors:
        raise SystemExit(f"{run_id}: invalid files: {run.errors}")
    expected = set(data.ARTIFACT_TYPES) - ({"01_revision_diff"} if not expect_revision else set())
    missing = expected - set(run.artifacts)
    if missing:
        raise SystemExit(f"{run_id}: missing artifacts: {sorted(missing)}")
    if run.qa_rounds != [1, 2] or not run.thumbnails or run.deck_file("pdf") is None:
        raise SystemExit(f"{run_id}: QA rounds or deck files incomplete")


def make_mock_runs() -> tuple[Path, Path]:
    """Write ``mock-demo`` (complete run) and ``mock-demo-revision`` (revision of it). Returns both dirs."""
    base_arts, base_qa = build_artifacts(BASE)
    base_dir = write_run(BASE_RUN_ID, BASE, base_arts, build_events(BASE, set(), base_qa), None, "", [], [])
    reused = ["03_issue_tree", "04_evidence", "06_realism", "07_storyline"]
    impacted = [s for s, *_ in _STAGE_PLAN if s not in reused]
    diff = extraction_diff(base_arts["01_extraction"], build_extraction(REVISED))  # as stage 01 writes it
    rev_arts, rev_qa = build_artifacts(REVISED, diff)
    diff |= {"reused_stages": reused, "impacted_stages": impacted,  # as stage 16 completes it
             "slide_changes": slide_changes(base_arts["10_deck_spec"], rev_arts["10_deck_spec"])}
    rev_arts["01_revision_diff"] = diff
    rev_dir = write_run(REVISION_RUN_ID, REVISED, rev_arts, build_events(REVISED, set(reused), rev_qa), BASE_RUN_ID, REVISION_REQUEST,
                        reused, impacted)
    return base_dir, rev_dir


# --------------------------------------------------------------------------- live replay


def replay(source_run_id: str = BASE_RUN_ID, delay: float = 0.4) -> str:
    """Replay a recorded run into a new run dir, event by event, so the Live tab can be demoed."""
    src = runstore.RUNS_DIR / source_run_id
    src_store = runstore.RunStore(source_run_id, create=False)
    final_manifest = src_store.manifest()
    if final_manifest is None:
        raise SystemExit(f"{source_run_id} has no manifest; run without --running first")
    run_id = runstore.new_run_id("mock-live")
    store = runstore.RunStore(run_id)
    print(f"replaying {source_run_id} into {store.dir} (select '{run_id}' in the UI)", flush=True)
    shutil.copy(src / "config.json", store.dir / "config.json")
    shutil.copy(src / "rfp.txt", store.dir / "rfp.txt")
    calls = iter(LLMCallRecord.model_validate_json(x) for x in (src / "llm_calls.jsonl").read_text().splitlines() if x.strip())
    cost, n_calls, tin, tout = 0.0, 0, 0, 0
    created = runstore.now_iso()
    for ev in src_store.events():
        if ev.type == "llm_call":
            c = next(calls)
            store.append_jsonl("llm_calls.jsonl", c)
            cost, n_calls, tin, tout = cost + c.cost_usd, n_calls + 1, tin + c.input_tokens, tout + c.output_tokens
        if ev.type == "artifact_written":
            _replay_artifact(src, store, ev.data)
        if ev.type == "run_finished":
            break
        store.emit(ev.type, ev.agent, ev.stage, ev.message, **ev.data)
        store.write_manifest(final_manifest.model_copy(update={
            "run_id": run_id, "created_at": created, "finished_at": None, "status": "running", "stages": [], "gate_decisions": [],
            "total_cost_usd": round(cost, 4), "llm_calls": n_calls, "total_input_tokens": tin, "total_output_tokens": tout}))
        time.sleep(delay)
    shutil.copytree(src / "exports", store.exports, dirs_exist_ok=True)
    store.emit("run_finished", "system", "run", "Run completed (replay)", status="completed")
    store.write_manifest(final_manifest.model_copy(update={"run_id": run_id, "created_at": created, "finished_at": runstore.now_iso()}))
    return run_id


def _replay_artifact(src: Path, store: runstore.RunStore, payload: dict[str, Any]) -> None:
    if payload.get("path") == "deck":
        shutil.copytree(src / "deck", store.deck_dir, dirs_exist_ok=True)
        return
    name = payload["name"]
    obj = data.load_artifact(src, name)
    rnd = payload.get("round")
    if rnd is not None and name in ("14_objections", "14_gate_history"):
        obj = [x for x in obj if x.round <= rnd]
        if name == "14_objections" and rnd == 1:
            obj = [o.model_copy(update={"status": "open", "response": "", "response_evidence_ids": []}) for o in obj]
    store.write_artifact(name, obj)


def main() -> None:
    """CLI entry point."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--running", action="store_true", help="after writing the mock runs, replay mock-demo live into a new run dir")
    ap.add_argument("--delay", type=float, default=0.4, help="seconds between replayed events (default 0.4)")
    args = ap.parse_args()
    base_dir, rev_dir = make_mock_runs()
    print(f"wrote {base_dir}\nwrote {rev_dir}")
    if args.running:
        print(f"replay finished: {replay(BASE_RUN_ID, args.delay)}")


if __name__ == "__main__":
    main()
