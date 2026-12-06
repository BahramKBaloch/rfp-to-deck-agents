"""Stage 01 Intake: file loaders, quote location, number matching, KPI arithmetic, id normalisation,
and the run_intake flow (with a fake LLM) including the targeted re-quote."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from documents import make_pdf
from docx import Document
from intake_builders import extraction, kpi

from rfp_engine.agent_1_research.stage_01_intake.extract import normalise_extraction, run_intake
from rfp_engine.agent_1_research.stage_01_intake.loader import load_rfp_text
from rfp_engine.agent_1_research.stage_01_intake.revise import apply_patch, patched_kpis
from rfp_engine.agent_1_research.stage_01_intake.schema import (
    ClientProfile,
    Constraint,
    DeliverableDraft,
    ExtractionPatch,
    IntakeBrief,
    IntakeTargets,
    QuoteFix,
    QuoteFixes,
    Requirement,
    RFPExtraction,
    ScopeArea,
)
from rfp_engine.agent_1_research.stage_01_intake.verify import (
    fix_magnitudes,
    kpi_arithmetic,
    locate_quote,
    quote_window,
    rescale_to_quote,
    stated_changes,
    value_in_text,
)
from rfp_engine.core import runstore
from rfp_engine.core.context import RunContext
from rfp_engine.core.schemas.run import RunConfig
from rfp_engine.core.tracing import Tracer
from rfp_engine.revision.diff import extraction_diff

os.environ["RFP_TRACING"] = "0"

# --------------------------------------------------------------------------- loader


def test_load_markdown_normalises_whitespace_but_keeps_lines(tmp_path: Path) -> None:
    p = tmp_path / "rfp.md"
    p.write_text("# Title\r\n\r\n\r\n\r\nLine   one with  gaps   \n| KPI | Today |\n")
    text = load_rfp_text(p)
    assert text == "# Title\n\nLine one with gaps\n| KPI | Today |\n"


def test_load_docx_includes_tables_in_order(tmp_path: Path) -> None:
    doc = Document()
    doc.add_heading("Request for Proposal", level=1)
    doc.add_paragraph("Budget must not exceed €2.5M.")
    table = doc.add_table(rows=2, cols=3)
    for i, cell in enumerate(["KPI", "Today", "Target"]):
        table.rows[0].cells[i].text = cell
    for i, cell in enumerate(["Churn", "1.9%", "0.9%"]):
        table.rows[1].cells[i].text = cell
    doc.add_paragraph("After the table.")
    p = tmp_path / "rfp.docx"
    doc.save(str(p))
    text = load_rfp_text(p)
    assert "# Request for Proposal" in text
    assert "| KPI | Today | Target |\n| Churn | 1.9% | 0.9% |" in text
    assert text.index("Budget must not exceed €2.5M.") < text.index("| Churn") < text.index("After the table.")


def test_load_pdf(tmp_path: Path) -> None:
    p = tmp_path / "rfp.pdf"
    p.write_bytes(make_pdf(["Investment cap: 6.5M", "Deck of 8 to 12 slides"]))
    text = load_rfp_text(p)
    assert "Investment cap: 6.5M" in text
    assert "Deck of 8 to 12 slides" in text


def test_load_rejects_unknown_format(tmp_path: Path) -> None:
    p = tmp_path / "rfp.xlsx"
    p.write_bytes(b"x")
    with pytest.raises(ValueError, match="unsupported"):
        load_rfp_text(p)


# --------------------------------------------------------------------------- locate_quote / numbers


RFP = """## Hard constraints

- ≤ $8M total investment over three years
- **Scope:** statement of work
| Product wastage | $15M | $7.5M | −50% |
The programme must deliver “measurable cash benefits” within nine months of mobilisation – no exceptions.
"""


@pytest.mark.parametrize("quote,expected", [
    ("≤ $8M total investment over three years", "exact"),
    ("Scope: statement of work", "exact"),  # markdown emphasis ignored
    ("| Product wastage | $15M | $7.5M | -50% |", "exact"),  # unicode minus vs hyphen
    ('deliver "measurable cash benefits" within nine months of mobilisation - no exceptions', "exact"),
    ("THE PROGRAMME MUST DELIVER", "exact"),  # case-insensitive
    ("The programme must deliver measurable cash benefit within nine months of mobilisation", "fuzzy"),
    ("The budget is capped at ten million dollars over five years", None),
    ("eight", None),
    ("", None),
])
def test_locate_quote(quote: str, expected: str | None) -> None:
    assert locate_quote(quote, RFP) == expected


def test_locate_quote_across_line_breaks() -> None:
    assert locate_quote("over three years - **Scope:**", RFP.replace("- **Scope", "\n- **Scope")) == "exact"


@pytest.mark.parametrize("value,text,expected", [
    (49, "a 49% reduction", True),
    (0.49, "cut waste by 49 per cent", True),
    (49, "a share of 0.49", True),
    (2.1e9, "£2.1 billion of sales at risk", True),
    (2.1e9, "$2.1bn at risk", True),
    (4.9, "improved by 4.9pp", True),
    (41_200_000, "Fuel cost | $41.2M a year", True),
    (-12, "down 12%", True),
    (14200, "14,200 per year", True),
    (50, "a 49% reduction", False),
    (2024, "published in 2023", False),
    (12.7, "die Quote lag bei 12,7 % im Jahr 2023", True),
    (1_234_567, "Kosten von 1.234.567 EUR", True),
    (48_600_000, "| Maintenance cost | €48,6 Mio. per year |", True),
    (14_200, "| MTBF | 14.200 km | 18.000 km |", True),
    (2_750_000, "must not exceed €2,75 Mio.", True),
    (142_005, "a ratio of 14.2005", False),
    (12.7, "a 12,700 unit fleet", False),
])
def test_value_in_text(value: float, text: str, expected: bool) -> None:
    assert value_in_text(value, text) is expected


def test_stated_changes() -> None:
    assert stated_changes("| Gross margin | 25% | 30% | +5 pts |") == [(5.0, "pts")]
    assert stated_changes("$41.2M a year | down 12%") == [(-12.0, "%")]
    assert stated_changes("| $412M | $370M (−15%) |") == [(-15.0, "%")]
    assert stated_changes("halve it") == [(-50.0, "%")]
    assert stated_changes("a 20-30% range") == []


@pytest.mark.parametrize("value,quote,expected", [
    (41.2, "| Fuel cost | $41.2M a year | down 12% |", 41_200_000),
    (7.2, "| Assisted contact volume | 7.2M per year | 5.4M per year |", 7_200_000),
    (41_200_000, "| Fuel cost | $41.2M a year |", None),
    (38.5, "| Cost-to-serve | £38.50 per year |", None),
    (7.4, "| AHT | 7.4 minutes | 5.5 minutes |", None),
    (99, "| Fuel cost | $41.2M a year |", None),
])
def test_rescale_to_quote(value: float, quote: str, expected: float | None) -> None:
    assert rescale_to_quote(value, quote) == expected


def test_fix_magnitudes_rescales_kpis_and_budget() -> None:
    from rfp_engine.agent_1_research.stage_01_intake.schema import Constraint

    ex = extraction([kpi("K-01", "Fuel", 41.2, -12, "| Fuel cost | $41.2M a year | down 12% |", relative=True)])
    ex.constraints = [Constraint(id="C-01", kind="budget_cap", text="cap", amount=6.5, currency="GBP", period_months=None,
                                 months=None, solution="", metric="", threshold=None, rule="", is_ambiguous=False,
                                 ambiguity_note="", source_quote="must not exceed £6.5M.")]
    notes = fix_magnitudes(ex)
    assert ex.kpis[0].baseline == 41_200_000 and ex.kpis[0].target == -12
    assert ex.constraints[0].amount == 6_500_000 and len(notes) == 2


def test_fix_magnitudes_ignores_durations_and_non_money_units() -> None:
    ex = extraction([kpi("K-01", "Handle time", 6, 4, "| Handle time | 6m | 4m | 18m |", unit="minutes"),
                     kpi("K-02", "Churn", 2.1, 1.8, "| Churn | 2.1% | 1.8% | 18m |", unit="pct"),
                     kpi("K-03", "Customers", 2.3, 2.6, "| Customers | 2.3M | 2.6M |", unit="count", direction="up")])
    notes = fix_magnitudes(ex)
    assert (ex.kpis[0].baseline, ex.kpis[1].baseline) == (6, 2.1)
    assert ex.kpis[2].baseline == 2_300_000 and len(notes) == 2


def test_quote_window_keeps_original_case() -> None:
    text = "Intro. The National Audit found 89.7% Availability in 2024. More text follows here."
    window = quote_window("the national audit found 89.7% availability", text, radius=10)
    assert "National Audit found 89.7% Availability" in window


# --------------------------------------------------------------------------- KPI arithmetic


def test_kpi_arithmetic_consistent_kpis_have_no_findings() -> None:
    ex = extraction([
        kpi("K-01", "Revenue", 500e6, 575e6, "| Annual revenue | $500M | $575M | +15% |", direction="up"),
        kpi("K-02", "Margin", 25, 30, "| Gross margin | 25% | 30% | +5 pts |", unit="pct", direction="up"),
        kpi("K-03", "Wastage", 15e6, 7.5e6, "| Product wastage | $15M | $7.5M | −50% |"),
    ])
    assert kpi_arithmetic(ex) == []


def test_kpi_arithmetic_flags_inconsistent_change() -> None:
    ex = extraction([kpi("K-01", "Wastage", 15e6, 7.5e6, "| Product wastage | $15M | $7.5M | −40% |")])
    findings = kpi_arithmetic(ex)
    assert len(findings) == 1 and "inconsistent" in findings[0] and "-50.0%" in findings[0]


def test_kpi_arithmetic_relative_target_missing_values_and_direction() -> None:
    ex = extraction([
        kpi("K-01", "Fuel", 41.2e6, -12, "| Fuel cost | $41.2M a year | down 12% | 12 months |", relative=True),
        kpi("K-02", "Claims", None, -50, "| Damage claims | not sure | halve it | 12 months |", relative=True),
        kpi("K-03", "Empty running", 27, None, "| Empty running | 27% | TBC | ? |", unit="pct", horizon=None),
        kpi("K-04", "OTD", 88, 80, "| On-time | 88% | 80% |", unit="pct", direction="up"),
    ])
    text = "\n".join(kpi_arithmetic(ex))
    assert "implied target level = 36,256,000" in text
    assert "K-02 Claims: no baseline" in text
    assert "K-03 Empty running: no target" in text and "K-03 Empty running: no time horizon" in text
    assert "K-04 OTD: direction 'up' disagrees" in text


def test_kpi_arithmetic_flags_value_missing_from_quote() -> None:
    ex = extraction([kpi("K-01", "Revenue", 500e6, 600e6, "| Annual revenue | $500M | $575M |", direction="up")])
    assert any("target 600,000,000 does not appear" in f for f in kpi_arithmetic(ex))


# --------------------------------------------------------------------------- normalisation + run_intake


def _req(id: str, scope: str, quote: str) -> Requirement:
    return Requirement(id=id, text="do it", category="scope", scope_area_id=scope, must_have=True, source_quote=quote)


def test_normalise_extraction_renumbers_and_remaps() -> None:
    ex = extraction([kpi("KPI1", "Revenue", 1, 2, "q", direction="up"), kpi("x", "Cost", 2, 1, "q")])
    ex.scope_areas = [ScopeArea(id="S3", name="A", items=[], source_quote=""), ScopeArea(id="S7", name="B", items=[], source_quote="")]
    ex.requirements = [_req("R9", "S7", ""), _req("R2", "S99", "")]
    ex.kpis[0].currency = "usd"
    out = normalise_extraction(ex)
    assert [k.id for k in out.kpis] == ["K-01", "K-02"]
    assert [s.id for s in out.scope_areas] == ["S-01", "S-02"]
    assert [(r.id, r.scope_area_id) for r in out.requirements] == [("R-01", "S-02"), ("R-02", "")]
    assert out.kpis[0].currency == "USD"


def test_normalise_extraction_maps_currency_symbols_to_client_iso() -> None:
    ex = extraction([kpi("K1", "Revenue", 1, 2, "q", direction="up")])
    ex.client.currency = "eur"
    ex.kpis[0].currency = "€"
    out = normalise_extraction(ex)
    assert out.client.currency == "EUR" and out.kpis[0].currency == "EUR"


class FakeLLM:
    """Stands in for LLMClient.structured: dispatches on the prompt variables."""

    def __init__(self, brief: IntakeBrief, targets: IntakeTargets, fixes: QuoteFixes) -> None:
        self.brief, self.targets, self.fixes = brief, targets, fixes
        self.calls: list[str] = []

    def structured(self, role: str, prompt: str, schema: type, *, stage: str, variables: dict[str, Any], **_: Any) -> Any:
        part = variables["part"]
        self.calls.append(part)
        return {"brief": self.brief, "targets": self.targets, "requote": self.fixes}[part]


def test_run_intake_verifies_quotes_and_requotes_failures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runstore, "RUNS_DIR", tmp_path)
    rfp = "Budget: no more than £6.5M in total.\n| Churn | 1.9% | 0.9% | 12 months |\nDeck of 8 to 12 slides.\n"
    brief = IntakeBrief(
        client=ClientProfile(name="Acme", industry="telecom", size_facts=[], problem_statement="", currency="gbp"),
        deliverable=DeliverableDraft(deck_format="deck", slide_min=12, slide_max=8, aspect="", layout_rules=[],
                                     required_sections=[], other=[], source_quote="Deck of 8 to 12 slides."),
        scope_areas=[], requirements=[], evaluation_criteria=[], open_questions=["CES undefined"])
    con = Constraint(id="C1", kind="budget_cap", text="cap", amount=6.5e6, currency="", period_months=None, months=None,
                     solution="", metric="", threshold=None, rule="", is_ambiguous=False, ambiguity_note="",
                     source_quote="Budget: no more than 6.5 million pounds")  # paraphrased -> fails
    targets = IntakeTargets(kpis=[kpi("K1", "Churn", 1.9, 0.9, "| Churn | 1.9% | 0.9% | 12 months |", unit="pct")],
                            constraints=[con])
    fixes = QuoteFixes(fixes=[QuoteFix(id="C-01", source_quote="Budget: no more than £6.5M in total.")])
    store = runstore.RunStore("t-intake")
    llm = FakeLLM(brief, targets, fixes)
    ctx = RunContext(store=store, llm=llm, tracer=Tracer("t", "t"), config=RunConfig(rfp_path="x.md"), rfp_text=rfp)
    ex = run_intake(ctx)
    assert sorted(llm.calls) == ["brief", "requote", "targets"]
    assert ex.constraints[0].source_quote == "Budget: no more than £6.5M in total."
    assert ex.constraints[0].currency == "GBP" and ex.client.currency == "GBP"
    assert (ex.deliverable.slide_min, ex.deliverable.slide_max) == (8, 12)
    report = store.read_artifact("01_intake_report")
    assert report["quote_verification_rate"] == 1.0 and report["requote_attempted"] is True
    assert any(c["requoted"] for c in report["quote_checks"])
    assert store.read_artifact("01_extraction", RFPExtraction).kpis[0].id == "K-01"


# --------------------------------------------------------------------------- revision: patch the parent brief


def _patch(**kw: Any) -> ExtractionPatch:
    base: dict[str, Any] = {"summary": "s", "kpis": [], "constraints": [], "requirements": [], "deliverable_changed": [],
                            "removed_ids": [], "open_questions_added": []}
    return ExtractionPatch(**(base | kw))


def _parent() -> RFPExtraction:
    ex = extraction([kpi("K-01", "Revenue", 1, 2, "q1", direction="up"), kpi("K-02", "Availability", 88, 97, "q2", unit="pct", direction="up")])
    ex.requirements = [_req("R-01", "", "r1"), _req("R-02", "", "r2")]
    return ex


def test_apply_patch_changes_only_the_named_kpi_and_keeps_ids() -> None:
    parent = _parent()
    changed = parent.kpis[1].model_copy(update={"target": 92.0, "source_quote": "from 97% to 92%"})
    ex, notes = apply_patch(parent, _patch(kpis=[changed]))
    assert notes == [] and [k.id for k in ex.kpis] == ["K-01", "K-02"]
    assert ex.kpis[1].target == 92.0 and ex.kpis[0] == parent.kpis[0] and ex.requirements == parent.requirements
    assert parent.kpis[1].target == 97  # parent untouched
    diff = extraction_diff(parent, ex)
    assert diff["added"] == [] and diff["removed"] == []
    assert [(m["kind"], m["new_id"], list(m["changes"])) for m in diff["modified"]] == [("kpi", "K-02", ["target"])]


def test_apply_patch_adds_removes_and_flags_unknown_ids() -> None:
    parent = _parent()
    ex, notes = apply_patch(parent, _patch(requirements=[_req("NEW", "", "r3")], removed_ids=["R-01", "K-99"],
                                           open_questions_added=["which store format?"]))
    assert [r.id for r in ex.requirements] == ["R-02", "R-03"]
    assert notes == ["removed id K-99 not in the brief - ignored"]
    assert ex.open_questions[-1] == "which store format?"


def _osa_parent() -> RFPExtraction:
    return extraction([kpi("K-01", "Availability", 88, 97, "| Availability | 88% | 97% | +9 pts |", unit="pct", direction="up")])


def test_patched_kpi_baseline_is_checked_against_the_parent_quote() -> None:
    """A change-request quote that states only the new target must not flag the unchanged baseline as missing."""
    parent = _osa_parent()
    changed = parent.kpis[0].model_copy(update={"target": 92.0, "source_quote": "lowering the target from **97%** to **92%**"})
    ex, _ = apply_patch(parent, _patch(kpis=[changed]))
    prior = patched_kpis(parent, ex)
    assert list(prior) == ["K-01"] and prior["K-01"].target == 97
    assert any("baseline 88 does not appear" in f for f in kpi_arithmetic(ex))  # without the parent: the old false finding
    assert kpi_arithmetic(ex, prior) == []
    # a baseline the change request DID change must still appear in its own quote
    rebased = changed.model_copy(update={"baseline": 85.0})
    ex2, _ = apply_patch(parent, _patch(kpis=[rebased]))
    assert any("baseline 85 does not appear" in f for f in kpi_arithmetic(ex2, patched_kpis(parent, ex2)))


def test_patched_kpi_quote_restating_the_old_change_is_not_inconsistent() -> None:
    """'(today 88%, so +4 pts instead of +9 pts)': the +9 pts is the parent's change, not a claim about the new target."""
    parent = _osa_parent()
    quote = "from **97%** to **92%** (today 88%, so +4 pts instead of +9 pts)"
    ex, _ = apply_patch(parent, _patch(kpis=[parent.kpis[0].model_copy(update={"target": 92.0, "source_quote": quote})]))
    assert any("+9 pts" in f for f in kpi_arithmetic(ex))
    assert kpi_arithmetic(ex, patched_kpis(parent, ex)) == []
    wrong = quote.replace("+4 pts", "+5 pts")  # a wrong statement about the NEW target is still caught
    ex2, _ = apply_patch(parent, _patch(kpis=[parent.kpis[0].model_copy(update={"target": 92.0, "source_quote": wrong})]))
    assert any("+5 pts" in f for f in kpi_arithmetic(ex2, patched_kpis(parent, ex2)))


def test_run_intake_with_parent_patches_instead_of_extracting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runstore, "RUNS_DIR", tmp_path)
    parent = _parent()
    parent.kpis[1].source_quote = "| Availability | 88% | 97% |"
    changed = parent.kpis[1].model_copy(update={"target": 92.0, "source_quote": "from 97% to 92%"})

    class PatchLLM:
        def __init__(self) -> None:
            self.prompts: list[str] = []

        def structured(self, role: str, prompt: str, schema: type, **_: Any) -> Any:
            self.prompts.append(prompt)
            return _patch(kpis=[changed]) if schema is ExtractionPatch else QuoteFixes(fixes=[])

    llm = PatchLLM()
    rfp = "q1 | Availability | 88% | 97% | r1 r2\n## CLIENT CHANGE REQUEST\nWe lower availability from 97% to 92%."
    ctx = RunContext(store=runstore.RunStore("t-rev"), llm=llm, tracer=Tracer("t", "t"),
                     config=RunConfig(rfp_path="x.md", change_request="from 97% to 92%"), rfp_text=rfp)
    ex = run_intake(ctx, parent=parent)
    assert llm.prompts[0] == "01_intake.revise"  # patched: no full re-extraction ("brief"/"targets" calls)
    assert llm.prompts[1:] in ([], ["01_intake"])  # at most the targeted re-quote of placeholder quotes
    report = ctx.store.read_artifact("01_intake_report")
    assert "K-02" not in report["unverified_item_ids"]  # the changed KPI is quoted from the change request
    assert not any(f.startswith("K-02") for f in report["arithmetic_findings"])  # baseline 88 is in the parent's quote
    assert ex.kpis[1].target == 92.0 and ex.kpis[1].id == "K-02"
    messages = [e.message for e in ctx.store.events()]
    assert any("verified in the RFP and change request" in m for m in messages)


def test_run_intake_quote_check_names_only_the_rfp_without_a_change_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runstore, "RUNS_DIR", tmp_path)
    rfp = "| Churn | 1.9% | 0.9% | 12 months |\nDeck of 8 to 12 slides.\n"
    brief = IntakeBrief(
        client=ClientProfile(name="Acme", industry="telecom", size_facts=[], problem_statement="", currency="GBP"),
        deliverable=DeliverableDraft(deck_format="deck", slide_min=8, slide_max=12, aspect="", layout_rules=[],
                                     required_sections=[], other=[], source_quote="Deck of 8 to 12 slides."),
        scope_areas=[], requirements=[], evaluation_criteria=[], open_questions=[])
    targets = IntakeTargets(kpis=[kpi("K1", "Churn", 1.9, 0.9, "| Churn | 1.9% | 0.9% | 12 months |", unit="pct")], constraints=[])
    ctx = RunContext(store=runstore.RunStore("t-intake-plain"), llm=FakeLLM(brief, targets, QuoteFixes(fixes=[])),
                     tracer=Tracer("t", "t"), config=RunConfig(rfp_path="x.md"), rfp_text=rfp)
    run_intake(ctx)
    quote_msgs = [e.message for e in ctx.store.events() if e.message.startswith("Quote check:")]
    assert len(quote_msgs) == 1 and "verified in the RFP;" in quote_msgs[0]
