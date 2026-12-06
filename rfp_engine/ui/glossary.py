"""One source of truth for every code and label the UI shows (tiers, checks, statuses, id prefixes, ...).

Each group maps the exact engine value (the key) to a short plain name and a one-line meaning. Tabs use
``label`` / ``name`` / ``meaning`` for cells and badges, ``help_text`` for ``help=`` tooltips and ``legend`` for the
"How to read this tab" box, so a term means the same thing on every tab. The Glossary page shows every group.

Keys come from the engine wherever possible (schema Literals, the stage registry, the D-check list, config.yaml);
``tests/ui/test_glossary.py`` fails when the engine gains a value this file does not explain.
Unknown keys (e.g. values in old runs) fall back to the raw key, so nothing breaks.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import streamlit as st

from rfp_engine.agent_3_qa.stage_12_checks.checks import CHECKS
from rfp_engine.agent_3_qa.stage_14_gate.schema import ROUTING
from rfp_engine.registry import AGENTS, STAGES
from rfp_engine.ui.helpers import md

MIN_RUBRIC = 3.5  # the gate's rubric bar (agent_3_qa/stage_14_gate/gate.py, decide(min_rubric=3.5))


@dataclass(frozen=True)
class Entry:
    label: str  # short plain name, e.g. "Industry body / academic"
    meaning: str  # one short line


@dataclass(frozen=True)
class Group:
    title: str
    intro: str  # one line
    entries: dict[str, Entry]


def _g(title: str, intro: str, rows: dict[str, tuple[str, str]]) -> Group:
    return Group(title, intro, {k: Entry(lbl, mng) for k, (lbl, mng) in rows.items()})


# --------------------------------------------------------------------------- derived from the engine

_CHECK_RULES = {
    "D1": "Every id, number source and chart source points at something real.",
    "D2": "Every RFP and evidence quote is found in its source (exact, or a ≥ 92% near match).",
    "D3": "Every number on a slide is tied to a source (EV-, K-/C-, CALC:, ASSUMPTION:).",
    "D4": "Recomputing the business case gives the same figures as the slides.",
    "D5": "Each client constraint is respected; one row each, shown as D5:C-xx.",
    "D6": "One pool per lever, pools within baselines, working capital kept out of ROI.",
    "D7": "Every claim that is not an assumption cites accepted evidence or a client fact.",
    "D8": "Every must-have requirement and KPI appears on a slide.",
    "D9": "Every initiative and lever maps to an RFP requirement and scope area.",
    "D10": "Slide count in range, both columns filled, text within budget.",
    "D11": "Levers sized on T0-T2 or 2 independent non-T4 publishers, unless an assumption; weaker sources labelled.",
    "D12": "No guarantee or certainty words on slides.",
}
# D5 and D12 set their own severity when they run (CHECKS holds only the severity used if the check crashes)
_CHECK_SEVERITY = {"D5": "Severity varies by constraint kind",
                   "D12": "Major for guarantees, else minor"}


def _check_rows() -> dict[str, tuple[str, str]]:
    rows = {}
    for cid, name, sev, _fn in CHECKS:
        severity = _CHECK_SEVERITY.get(cid, sev.capitalize())
        rows[cid] = (name, f"{severity}. {_CHECK_RULES.get(cid, '')}".strip())
    return rows


def _stage_range(agent: str) -> str:
    nums = [s.number for s in STAGES if s.agent == agent]
    return f"stages {min(nums):02d}-{max(nums):02d}" if nums else ""


_AGENT_WORK = {
    "research": "RFP, constraints, evidence, value model, realism.",
    "strategy": "Storyline, solution, ghost deck, slides, render.",
    "qa": "Checks, critics, gate, responses, final deck.",
}


def _agent_rows() -> dict[str, tuple[str, str]]:
    rows = {a: (label, f"{_stage_range(a).capitalize()}: {_AGENT_WORK.get(a, '')}") for a, label in AGENTS.items()}
    rows["system"] = ("System", "Run-level events (start, finish), not a stage.")
    rows["value"] = ("Value (older runs)", "Shown only in older runs; now part of Agent 1.")
    rows["render"] = ("Render (older runs)", "Shown only in older runs; now part of Agent 2.")
    return rows


_CATEGORY_NAMES = {
    "hallucination": ("Made-up content", "Content with no source behind it"),
    "evidence": ("Weak evidence", "Evidence missing, weak or misread"),
    "double_count": ("Double counting", "The same money counted twice"),
    "constraint": ("Constraint breach", "A client constraint not respected"),
    "overpromise": ("Overpromise", "Guarantee or certainty language"),
    "logic": ("Logic", "Argument doesn't hold together"),
    "scope": ("Scope", "Outside or missing from the RFP scope"),
    "clarity": ("Clarity", "Hard to follow or mislabelled"),
    "format": ("Format", "Layout, slide count or text length"),
}


def _category_rows() -> dict[str, tuple[str, str]]:
    return {c: (n, f"{m}. Owner: {ROUTING.get(c, '?')}.") for c, (n, m) in _CATEGORY_NAMES.items()}


_PNL = {
    "revenue_margin": ("Revenue (margin only)", "Recovered revenue; only the margin share (default 25%) counts as profit."),
    "cost_reduction": ("Cost reduction", "Recurring cost saved, counted 1:1."),
    "cost_avoidance": ("Cost avoidance", "Future cost that won't be incurred, counted 1:1."),
    "working_capital_one_off": ("Working capital (one-off)", "One-time cash release, e.g. less inventory. Kept out of run-rate and ROI."),
    "non_financial": ("Non-financial", "No money modelled, e.g. a data-governance enabler."),
}

# --------------------------------------------------------------------------- the groups

GROUPS: dict[str, Group] = {
    "tier": _g("Source tier", "How far a source is trusted. Levers need T0-T2 or 2 independent non-T4 publishers unless an assumption (D11).", {
        "T0": ("Client's own RFP", "The client's stated numbers (EV-K- items). Not independently verified."),
        "T1": ("Industry body / academic", "Statistics agency, regulator, industry body or peer-reviewed research."),
        "T2": ("Consultancy / analyst", "A recognised consultancy or analyst firm's own research."),
        "T3": ("Vendor", "A vendor reporting its own results. Labelled vendor-reported and discounted."),
        "T4": ("Press / blog", "News, trade press, blogs. Context only: can't size a lever; needs a callout if shown on a slide."),
    }),
    "check": _g("Deterministic checks (D1-D12)",
                "Code-only tests run every QA round. A failed blocker/major check blocks a pass and can't be argued away.",
                _check_rows()),
    "severity": _g("Severity", "'Blocking' means blocker or major.", {
        "blocker": ("Would mislead the client", "Blocks a pass. E.g. a number contradicted by its source."),
        "major": ("Weakens credibility", "Blocks a pass. E.g. an unflagged assumption behind a headline number."),
        "minor": ("Polish only", "Never blocks the gate."),
    }),
    "gate": _g("Gate decision (QA result)", "Code-only decision at the end of each QA round (stage 14).", {
        "pass": ("Passed QA", f"No failed blocking check, no open blocker/major objection, every critic score ≥ {MIN_RUBRIC}."),
        "revise": ("Sent back for rework", "Not passing yet; fixes go back to the authors and another QA round runs."),
        "force_exit": ("Sent with open issues", "Round cap reached while still failing. Blocker/major objections still open go on an Open issues slide."),
    }),
    "gate_rule": _g("Gate pass rules", "Pass needs all three. Miss one = revise, or force_exit at the round cap.", {
        "checks": ("No failed blocking check", "Every blocker/major D-check passed this round."),
        "objections": ("No open blocker/major objection", "Counts this round's objections, incl. one per target of each failed check (up to 6 per check)."),
        "rubric": (f"Lowest critic score ≥ {MIN_RUBRIC}", "Scores are whole numbers, so every score must be 4 or 5."),
        "round_cap": ("Round cap", "Max QA rounds for this run. Failing at the cap = force_exit."),
        "not_assessed": ("Rubric not assessed", "No critic ran; 'rubric min' then shows 0.0, which is not a score."),
    }),
    "run_status": _g("Run status", "State of the run process, not deck quality (see the QA result for that).", {
        "running": ("Running", "The engine is working on this run now."),
        "starting": ("Starting", "Just launched; no manifest written yet."),
        "completed": ("Run finished", "The run reached the end. Says nothing about deck quality: see the QA result."),
        "failed": ("Run crashed", "An error stopped the run."),
        "stopped": ("Stopped (budget)", "Cost cap or provider credits ran out; partial outputs kept."),
        "stalled": ("Stalled", "Says running, but nothing written for 30 min (worker lost)."),
        "incomplete": ("Incomplete", "No manifest and idle for 10+ min; it never got going."),
    }),
    "stage_status": _g("Stage status", "One badge per stage. QA stages loop, but each shows once.", {
        "done": ("Done", "Finished."),
        "running": ("Running", "Working now."),
        "cached": ("Reused from parent run", "Revision only: unchanged inputs, so copied from the parent run."),
        "failed": ("Failed", "An error stopped this stage."),
        "stopped": ("Stopped", "Was running when the run stopped."),
        "skipped": ("Skipped", "Not run (allowed, but the engine never skips today)."),
    }),
    "objection_status": _g("Objection status", "Where each objection in the ledger stands.", {
        "open": ("Open", "Raised, not answered yet. Minor ones are never answered."),
        "fixed": ("Fix planned", "Accepted, not yet verified. If it didn't hold, a new row comes back ('Not resolved: …' from critics)."),
        "rebutted": ("Rebutted", "Authors argued it's wrong, citing ids. Stands unless raised again."),
        "rebuttal_rejected": ("Rebuttal rejected", "Raised again (same target and category) as a new row. Not re-answered; carried to Open issues at the round cap."),
        "waived": ("Waived", "Allowed by the schema; never set today."),
        "carried_to_open_issues": ("Carried to Open issues", "Still open at the round cap. The slide shows up to 5 blockers + 5 majors; speaker notes list all."),
    }),
    "raised_by": _g("Raised by", "Who raised the objection.", {
        "partner": ("Partner critic", "LLM critic: 'would I send this to the client?'"),
        "ceo": ("Client CEO critic", "LLM critic in the client's shoes: 'would I approve this?'"),
        "deterministic": ("Failed check", "Made from a failed D-check. Can't be rebutted, only fixed."),
    }),
    "owner": _g("Owner", "Who must answer an objection; set by its category.", {
        "research": ("Research", "Evidence and sources. Answered by Agent 1."),
        "value": ("Numbers", "Value model and business case. Answered by Agent 1 (not a 4th agent)."),
        "strategy": ("Strategy", "Storyline, slides and wording. Answered by Agent 2."),
    }),
    "route": _g("Rework route", "Where rework goes after 15 Respond, set by the owners of accepted fixes.", {
        "rework_numbers": ("Redo the numbers", "Back to 05 Value model, then 06-08 and 10-11. Evidence isn't refetched."),
        "rework_slides": ("Redo the slides", "Back to 10 Slides (only the targeted slides if all targets are slides)."),
        "rebuttals_only": ("Rebuttals only", "Nothing to rework; straight back to 12 Checks."),
    }),
    "category": _g("Objection category", "What kind of problem it is. The category sets the owner.", _category_rows()),
    "agent": _g("Agents", "Three agents own the 16 stages.", _agent_rows()),
    "id_prefix": _g("Id prefixes", "Every item has a stable id; the prefix says what it is.", {
        "R-": ("Requirement", "A requirement extracted from the RFP (stage 01)."),
        "K-": ("KPI target", "A client KPI with baseline and target (stage 01)."),
        "C-": ("Constraint", "A client rule, e.g. a budget cap (stage 01)."),
        "S-": ("Scope area", "A workstream named in the RFP (stage 01)."),
        "I-": ("Issue", "A branch of the issue tree (stage 03)."),
        "RC-": ("Root cause", "A root-cause hypothesis (stage 03)."),
        "Q-": ("Research question", "A question the evidence search answers (stage 03)."),
        "SRC-": ("Source", "A web page considered as evidence. SRC-000 = the RFP (stage 04)."),
        "EV-": ("Evidence item", "A verified benchmark figure with a quote found in its source (stage 04)."),
        "EV-K-": ("Client baseline (T0)", "The client's own KPI baseline, quoted from the RFP (stage 04)."),
        "P-": ("Value pool", "Baseline money levers act on (stage 05)."),
        "POOL-": ("Value pool", "Same as P-; older id style (stage 05)."),
        "LV-": ("Value lever", "One way to create value, sized by code (stage 05)."),
        "COST-": ("Cost line", "One programme cost line (stage 05)."),
        "CL-": ("Claim", "A statement the deck may make, with its evidence (stage 06)."),
        "IN-": ("Initiative", "A piece of the proposed solution (stage 08)."),
        "RK-": ("Risk", "A delivery risk with mitigation (stage 08)."),
        "SL-": ("Slide", "A slide id, not its position in the deck (stage 10)."),
        "OBJ-": ("Objection", "OBJ-<round>-<number>, e.g. OBJ-02-05 (stage 14)."),
        "DECK": ("Whole deck", "Objection target: the deck as a whole."),
        "CALC:": ("Computed number", "Calculated by the value engine, e.g. CALC:business_case.roi_horizon.base."),
        "ASSUMPTION:": ("Assumption", "A number that rests on a flagged assumption."),
        "pack-": ("Evidence pack", "A frozen set of search results that later runs can replay."),
    }),
    "realism": _g("Realism verdict", "Can the client's KPI target be reached, given the evidence? (stage 06)", {
        "realistic": ("Realistic", "Required change is at or below the base of what evidence supports."),
        "stretch": ("Stretch", "Between the base and high end of the achievable range."),
        "unrealistic": ("Unrealistic", "Beyond the high end, the money available, or best-in-class."),
        "undeterminable": ("Can't tell", "Baseline, target or evidence missing."),
    }),
    "source_status": _g("Source status", "What happened to each web page the search found.", {
        "accepted": ("Kept", "Passed every check and gave at least one verified figure."),
        "rejected": ("Rejected", "Failed a step; see its reason codes."),
        "pending": ("In progress", "Still being processed (only seen mid-run)."),
    }),
    "reject_reason": _g("Reject reasons", "Why a source was dropped. One source can have several.", {
        "off_topic": ("Off topic", "No figure for the metrics asked."),
        "wrong_metric_definition": ("Wrong metric", "Measures something that only sounds similar."),
        "wrong_geography_or_segment": ("Wrong market", "Industry, segment or region not comparable."),
        "stale": ("Too old", "Older than 8 years and not foundational."),
        "vendor_only_no_baseline": ("Vendor claim, no baseline", "Vendor improvement claim with no baseline, sample or method."),
        "quote_not_found": ("Quote not found", "The quote isn't in the stored page."),
        "number_not_in_quote": ("Number not in quote", "The figure isn't in its own quote."),
        "unsupported_by_source": ("Not supported", "The checker model says the passage doesn't back the figure."),
        "paywalled_or_unfetchable": ("Couldn't fetch", "Paywalled, login-only or failed to load (not retried from a frozen pack)."),
        "duplicate": ("Duplicate", "Same page or same text as another source."),
        "low_tier_only": ("Press only", "T4 source with no underlying study named."),
        "prompt_injection_detected": ("Prompt injection", "Page text contained instructions aimed at AI."),
    }),
    "found_via": _g("Found via", "How the source was found.", {
        "web_search": ("Live web search", "Found by a web search in this run."),
        "seed": ("Seed URL", "Supplied up front as a starting source."),
        "cache": ("Frozen evidence pack", "Replayed from a stored evidence pack, not searched again."),
        "client": ("Client RFP", "The RFP itself (SRC-000)."),
    }),
    "quote_match": _g("Quote match", "How the quote was found in the source.", {
        "exact": ("Exact match", "Found word for word in the stored page."),
        "fuzzy": ("Near match", "Found with ≥ 92% similarity (small formatting differences)."),
        "client_rfp": ("Client RFP", "Quoted from the RFP; a client figure, not web-checked."),
    }),
    "support": _g("Support", "Does the passage around the quote back the figure? (a checker model decides)", {
        "supported": ("Supported", "The passage backs the figure."),
        "partial": ("Partly supported", "Backs it only in part; claim confidence drops a step."),
        "unsupported": ("Unsupported", "Doesn't back it; the figure is rejected."),
    }),
    "constraint_kind": _g("Constraint kind", "The kind decides which D5 rule checks it.", {
        "budget_cap": ("Budget cap", "Spend limit (amount and period). Checked by code."),
        "time_to_value": ("Time to value", "Benefits must show within N months."),
        "excluded_solution": ("Excluded solution", "Something the client rules out (e.g. ERP replacement)."),
        "must_not_degrade": ("Must not get worse", "A metric that must not drop."),
        "accounting_rule": ("Accounting rule", "E.g. no double counting, cash-releasing only."),
        "data_condition": ("Data condition", "A data-maturity fact. Informs feasibility; not a hard check."),
        "other": ("Other", "Judged by the LLM only; code can't check it."),
    }),
    "constraint_check": _g("Constraint check", "Result of D5 in the latest QA round.", {
        "pass": ("Pass", "D5 passed. Can still be a warning or an LLM-judged (unchecked) kind."),
        "fail": ("Fail", "D5 failed: the proposal breaks this constraint."),
        "not checked": ("Not checked", "No QA round has checked it yet."),
    }),
    "pnl_effect": _g("P&L effect", "How a lever's money is counted. P&L = profit and loss.", _PNL),
    "pool_kind": _g("Pool kind", "What kind of money a value pool holds.",
                    {k: v for k, v in _PNL.items() if k != "non_financial"}),
    "cost_category": _g("Cost category", "Type of programme cost.", {
        "software": ("Software", "Licences, platforms, cloud."),
        "integration": ("Integration", "Connecting to existing systems."),
        "people": ("People", "Delivery team and staff time."),
        "change": ("Change management", "Training and adoption."),
        "data": ("Data", "Data cleansing, pipelines, quality work."),
        "contingency": ("Contingency", "Buffer for unknowns."),
        "other": ("Other", "Anything else."),
    }),
    "scenario": _g("Scenario", "Every modelled number is a range, never a single point.", {
        "low": ("Conservative", "Smallest lever impacts."),
        "base": ("Central case", "The figure the deck leads with."),
        "high": ("Optimistic", "Largest lever impacts."),
    }),
    "value_metric": _g("Business case figures", "Base case unless stated; hover for low/high. P&L only.", {
        "run_rate": ("Annual run-rate", "Yearly P&L benefit once every lever is fully ramped up."),
        "cumulative": ("Cumulative by month N", "Total P&L benefit earned up to the horizon month, before costs."),
        "roi": ("ROI over horizon", "Net: (benefit − cost) ÷ cost. E.g. 2.0x means benefit = 3× cost."),
        "payback": ("Payback", "First month when cumulative benefit ≥ cumulative cost."),
        "ttv_benefit": ("Benefit by time-to-value", "Benefit earned by the client's time-to-value deadline (a C- constraint)."),
        "working_capital": ("Working capital release", "One-off cash, e.g. less inventory. Kept out of run-rate, ROI and payback."),
        "headroom": ("Budget headroom", "Budget cap minus the costs that fall inside the cap's period."),
    }),
    "coverage": _g("Coverage", "Is each RFP requirement answered in the deck?", {
        "covered": ("Covered", "On a slide and linked to a claim, evidence, lever or initiative."),
        "partial": ("Partly covered", "On a slide with nothing linked, or linked but on no slide."),
        "gap": ("Gap", "Nothing linked and not declared out of scope."),
        "declared_out_of_scope": ("Out of scope", "Not covered, and the proposal says it's out of scope."),
    }),
    "archetype": _g("Slide archetype", "The layout template: what goes in the left and right columns.", {
        "title": ("Cover", "Title block | context and ask."),
        "exec_summary": ("Executive summary", "SCQA story | KPI target table."),
        "chart_insight": ("Chart + insight", "Native chart | so-what bullets."),
        "table_insight": ("Table + insight", "Table | commentary."),
        "cards": ("Cards", "2-4 initiative or lever cards | mapping and value."),
        "two_text": ("Two text columns", "Bullets | bullets."),
        "roadmap": ("Roadmap", "Phased plan | milestones and gates."),
        "risks": ("Risks", "Risk table | mitigations and decision ask."),
    }),
    "callout": _g("Slide callout", "A flagged note on a slide (max 2).", {
        "assumption": ("Assumption", "A number here rests on an assumption."),
        "data_gap": ("Data gap", "A metric or baseline is missing or undefined."),
        "risk": ("Risk", "A risk the reader must not miss."),
        "vendor_reported": ("Vendor-reported", "Uses a vendor (T3) figure."),
        "client_ask": ("Client ask", "A decision or input we need from the client."),
    }),
    "column_kind": _g("Column content", "What one slide column holds.", {
        "bullets": ("Bullets", "Bullet points."),
        "chart": ("Chart", "A native chart built from CALC: or EV- data."),
        "table": ("Table", "A table (cells show in the thumbnail and PPTX)."),
        "cards": ("Cards", "2-4 titled cards."),
        "kpi_tiles": ("KPI tiles", "2-6 big-number tiles."),
        "text": ("Text", "A short paragraph."),
    }),
    "chart_type": _g("Chart type", "Native PowerPoint chart types.", {
        "bar": ("Bar", "Horizontal bars."),
        "column": ("Column", "Vertical bars."),
        "stacked_column": ("Stacked column", "Vertical bars split into parts."),
        "waterfall": ("Waterfall", "Steps adding up to a total."),
        "line": ("Line", "A line over time."),
    }),
    "slide_change": _g("Slide changes", "Parent deck vs this deck, matched by title (≥ 80% similar). Slide ids aren't stable across runs.", {
        "unchanged": ("Unchanged", "Same title and content as the parent slide."),
        "changed": ("Changed", "Matched a parent slide; content (maybe title) changed."),
        "added": ("New", "No matching slide in the parent deck."),
        "removed": ("Dropped", "Parent slide with no match in this deck."),
    }),
    "revision_diff": _g("Requirement changes", "Changes to the client's requirements, not to slides.", {
        "added": ("Added", "A new KPI, constraint, scope area or requirement."),
        "removed": ("Removed", "An item the change request dropped."),
        "modified": ("Modified", "Same item, some field changed (old → new)."),
    }),
    "cache": _g("Cache (three meanings)", "'Cache' means three different things in this app.", {
        "evidence_pack": ("Frozen evidence pack", "Stored search results replayed; only questions not in the pack are searched live."),
        "llm_cache": ("LLM cache hit", "Same prompt answered from the saved response cache: $0, 0 tokens."),
        "stage_reuse": ("Reused from parent run", "Revision only: an unchanged stage copied from the parent run."),
    }),
    "rubric": _g("Critic rubric", f"Each critic scores 1 (poor) to 5 (exemplary). Gate needs every score ≥ {MIN_RUBRIC}.", {
        "evidence_strength": ("Evidence strength", "Numbers trace to the RFP, evidence or computed values."),
        "logic_and_structure": ("Logic and structure", "Clear pyramid argument, no overlapping drivers."),
        "realism_and_honesty": ("Realism and honesty", "Honest KPI verdicts, ranges, gaps disclosed."),
        "constraint_fit": ("Constraint fit", "Hard client constraints honoured."),
        "executive_clarity": ("Executive clarity", "A CEO gets what, cost and return in 2 minutes."),
        "actionability": ("Actionability", "Clear decision, 90-day plan, gates and owners."),
    }),
    "model_role": _g("Model roles", "Which job a model does (set in config.yaml).", {
        "intake": ("Intake", "Reads the RFP: requirements, KPIs, constraints."),
        "research": ("Research", "Issue tree, levers, realism, source screening."),
        "search": ("Search", "Web search for benchmark sources."),
        "extract": ("Extract", "Pulls benchmark figures out of sources."),
        "judge": ("Judge", "Checks a passage really supports a figure."),
        "strategy": ("Strategy", "Storyline, solution and ghost deck."),
        "slides": ("Slides", "Writes the slide content."),
        "critic_partner": ("Partner critic", "Reviews the deck as the firm's partner (different model family)."),
        "critic_ceo": ("CEO critic", "Reviews the deck as the client's CEO (different model family)."),
        "responder": ("Responder", "Authors' answers to QA objections."),
    }),
    "model_profile": _g("Model profile", "Which set of models the run used.", {
        "default": ("Default models", "Full-strength models from config.yaml."),
        "dev": ("Cheap dev models", "Small, cheap models for testing (config.yaml profiles.dev); lower quality."),
        "custom": ("Custom models", "Match no current config.yaml profile (set by hand, or config.yaml changed since)."),
    }),
    "evidence_mode": _g("Evidence mode", "Where benchmark evidence comes from.", {
        "live": ("Live search", "Searches the web for benchmarks."),
        "frozen": ("Frozen pack", "Replays a stored evidence pack; only questions not in the pack are searched live. Revisions reuse the parent's pack."),
    }),
    "stage_kind": _g("Stage kind", "Who does the work in a stage.", {
        "llm": ("LLM", "The LLM writes it; code validates and asks once for a repair."),
        "llm+code": ("LLM + code", "The LLM proposes; code also computes, verifies or corrects part of it."),
        "code": ("Code only", "No LLM."),
    }),
    "unit": _g("Units", "How a number is measured.", {
        "currency": ("Money", "In the RFP's currency."),
        "pct": ("Percent", "A percentage."),
        "pts": ("Percentage points", "Gap between two percentages: 92% → 97% is +5 pts."),
        "count": ("Count", "A number of things."),
        "days": ("Days", "A number of days."),
        "minutes": ("Minutes", "A number of minutes."),
        "ratio": ("Ratio", "One number divided by another."),
        "score": ("Score", "A score on some scale."),
        "other": ("Other", "Any other unit."),
    }),
    "requirement_category": _g("Requirement category", "What kind of RFP requirement it is.", {
        "scope": ("Scope", "Work the client wants done."),
        "deliverable": ("Deliverable", "What must be handed over, e.g. the deck."),
        "kpi": ("KPI", "A KPI target."),
        "constraint": ("Constraint", "A rule the proposal must respect."),
        "evaluation": ("Evaluation", "How proposals will be judged."),
        "context": ("Context", "Background facts."),
    }),
    "term": _g("Other terms", "Words used across tabs.", {
        "round": ("QA round", "One pass of 12 Checks → 13 Critique → 14 Gate (→ 15 Respond + rework)."),
        "not_resolved": ("'Not resolved: …'", "A critic re-raising an earlier 'fix planned' objection that didn't hold. A failed check just fails again, no prefix."),
        "unbound_number": ("Unbound number", "A number on a slide with no source. Fails D3."),
        "number_source": ("Number source (←)", "Each slide number shows ← its source: EV-, K-/C-, CALC: or ASSUMPTION:."),
        "assumption": ("Assumption flag", "A flagged estimate, not evidence-backed. It may still cite evidence that informs it."),
        "evidence_backed": ("Evidence-backed lever", "A lever not flagged as an assumption."),
        "claim": ("Claim", "A statement the deck may make, with evidence ids or an assumption flag."),
        "rebuttal": ("Rebuttal", "Authors argue an objection is wrong, citing ids. Failed checks can't be rebutted."),
        "would_sign": ("Would sign", "Critic's yes/no: would I send or approve it as is? Info only; the gate ignores it."),
        "ghost_deck": ("Ghost deck", "Slide titles only, planned before any slide is written."),
        "scqa": ("SCQA", "Situation, Complication, Question, Answer: the storyline shape."),
        "open_issues_slide": ("Open issues slide", "Added on force_exit if blocker/major objections are still open: up to 5 + 5 on the slide, all in speaker notes."),
        "what_changed_slide": ("What changed slide", "Code-built slide in a revision listing the requirement changes."),
        "revision": ("Revision run", "A re-run of a finished run against a change request."),
        "vendor_reported": ("Vendor-reported", "A figure from a vendor (T3); must carry a vendor_reported callout."),
    }),
}

# --------------------------------------------------------------------------- lookups


def _lookup(group: str, key: str) -> Entry | None:
    """Exact key, else the part before ':' (so ``D5:C-03`` finds D5 and ``CALC:kpi.K-01`` finds ``CALC:``)."""
    g = GROUPS.get(group)
    if g is None:
        return None
    key = str(key)
    if key in g.entries:
        return g.entries[key]
    base = key.partition(":")[0]
    return g.entries.get(base) or g.entries.get(base + ":")


def label(group: str, key: str) -> str:
    """``"T1 · Industry body / academic"``; an unknown key is returned unchanged."""
    e = _lookup(group, key)
    return f"{key} · {e.label}" if e else str(key)


def name(group: str, key: str) -> str:
    """The plain name only, e.g. ``"Fix planned"`` for ``fixed``; an unknown key is returned unchanged."""
    e = _lookup(group, key)
    return e.label if e else str(key)


def meaning(group: str, key: str) -> str:
    """The one-line meaning; ``""`` for an unknown key."""
    e = _lookup(group, key)
    return e.meaning if e else ""


def id_label(item_id: str) -> str:
    """Plain name of an id's kind from its prefix: ``"EV-K-01"`` -> ``"Client baseline (T0)"`` (``""`` if unknown)."""
    entries = GROUPS["id_prefix"].entries
    for prefix in sorted(entries, key=len, reverse=True):
        if str(item_id).startswith(prefix):
            return entries[prefix].label
    return ""


def id_row(prefix: str, shown: str | None = None, more: str = "") -> tuple[str, str]:
    """A legend ``extra`` row for an id prefix: ``("LV-", "**Value lever** · One way to create value ...")``."""
    return shown or prefix, f"**{name('id_prefix', prefix)}** · {meaning('id_prefix', prefix)} {more}".strip()


def help_text(group: str, keys: Iterable[str] | None = None) -> str:
    """Compact markdown for a ``help=`` tooltip: one ``**key** label - meaning`` line per entry."""
    g = GROUPS.get(group)
    if g is None:
        return ""
    lines = []
    for k in (g.entries if keys is None else keys):
        e = _lookup(group, k)
        if e:
            lines.append(f"**{k}** {e.label} - {e.meaning}")
    return md("  \n".join(lines))


def _cell(text: str) -> str:
    return md(text).replace("|", "\\|").replace("\n", " ")


def _table(rows: Iterable[tuple[str, str]], head: str = "Code") -> str:
    """Markdown table; codes are shown as `code`, free-text terms (head="Term") in bold."""
    fmt = "`{}`" if head == "Code" else "**{}**"
    out = [f"| {head} | Means |", "|---|---|"]
    out += [f"| {fmt.format(_cell(k))} | {_cell(v)} |" for k, v in rows]
    return "\n".join(out)


def _rows(group: str, keys: Iterable[str] | None = None) -> list[tuple[str, str]]:
    g = GROUPS[group]
    ks = g.entries if keys is None else [k for k in keys if k in g.entries]
    return [(k, f"**{g.entries[k].label}** · {g.entries[k].meaning}") for k in ks]


def legend(*groups: str, intro: str | None = None, extra: list[tuple[str, str]] | None = None,
           title: str = "How to read this tab", keys: dict[str, Iterable[str]] | None = None) -> None:
    """One closed expander explaining the codes on a tab: the intro line, then a Code | Means table per group.

    ``keys`` limits a group to the entries the tab shows, e.g. ``{"id_prefix": ["R-", "SL-"]}``.
    """
    with st.expander(f":material/info: {title}", expanded=False):
        if intro:
            st.markdown(md(intro))
        for group in groups:
            g = GROUPS.get(group)
            if g is None:
                continue
            st.markdown(f"**{md(g.title)}** · {md(g.intro)}")
            st.markdown(_table(_rows(group, (keys or {}).get(group))))
        if extra:
            st.markdown(_table(extra, head="Term"))


def render_group(group: str, keys: Iterable[str] | None = None) -> None:
    """One group for the Glossary page: heading, intro line and its table (optionally only ``keys``)."""
    g = GROUPS[group]
    st.markdown(f"#### {md(g.title)}")
    st.caption(md(g.intro))
    st.markdown(_table(_rows(group, keys)))
