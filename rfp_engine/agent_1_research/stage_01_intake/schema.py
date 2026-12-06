"""Stage 01 schemas: what the client asked for, extracted from the RFP with verbatim quotes."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from rfp_engine.core.schemas.common import Direction, Strict, Unit

ConstraintKind = Literal[
    "budget_cap",  # amount, currency, period_months
    "time_to_value",  # months (benefits must be measurable within N months)
    "excluded_solution",  # solution (e.g. "ERP replacement")
    "must_not_degrade",  # metric (+ optional threshold)
    "accounting_rule",  # rule (e.g. "no double counting", "cash-releasing only")
    "data_condition",  # rule (e.g. "uneven data maturity") - informs feasibility, not a hard check
    "other",  # LLM-judged only
]


# ---- LLM reply (internal to this stage) ----


class DeliverableDraft(Strict):
    """LLM-facing copy of DeliverableSpec. `format` is renamed because LLMClient.strict_schema strips any key
    called 'format' (it is also a JSON-schema keyword), which would silently drop the field from the schema."""

    deck_format: str
    slide_min: int | None
    slide_max: int | None
    aspect: str
    layout_rules: list[str]
    required_sections: list[str]
    other: list[str]
    source_quote: str

    def to_spec(self) -> DeliverableSpec:
        """Convert to the shared DeliverableSpec contract."""
        data = self.model_dump()
        data["format"] = data.pop("deck_format")
        return DeliverableSpec(**data)


class IntakeBrief(Strict):
    """LLM-facing part 1 of the extraction: who the client is and what they want back."""

    client: ClientProfile
    deliverable: DeliverableDraft
    scope_areas: list[ScopeArea]
    requirements: list[Requirement]
    evaluation_criteria: list[str]
    open_questions: list[str]


class IntakeTargets(Strict):
    """LLM-facing part 2 of the extraction: the numbers and the rules."""

    kpis: list[KPITarget]
    constraints: list[Constraint]


class ExtractionPatch(Strict):
    """Revision runs: the client's change request as edits to the parent run's extraction (only what changed).

    An item whose id is already in the brief replaces that item; any other id is a new item (code renumbers it).
    Kept small on purpose: providers cap the size of a strict JSON schema."""

    summary: str  # one sentence: what the client changed
    kpis: list[KPITarget]
    constraints: list[Constraint]
    requirements: list[Requirement]
    deliverable_changed: list[DeliverableDraft]  # empty = unchanged; at most one
    removed_ids: list[str]  # K-.., C-.., R-.. ids the client withdrew
    open_questions_added: list[str]


class QuoteFix(Strict):
    """LLM-facing: a corrected verbatim quote for one item ('' if no span supports it)."""

    id: str
    source_quote: str


class QuoteFixes(Strict):
    fixes: list[QuoteFix]


# ---- Output (handed to other stages) ----


class Requirement(Strict):
    id: str  # R-01
    text: str
    category: Literal["scope", "deliverable", "kpi", "constraint", "evaluation", "context"]
    scope_area_id: str  # S-01 or "" if not tied to a scope area
    must_have: bool
    source_quote: str  # verbatim substring of the RFP


class KPITarget(Strict):
    id: str  # K-01
    name: str
    unit: Unit
    currency: str  # ISO code when unit == "currency", else ""
    baseline: float | None  # None -> data gap
    target: float | None  # None -> data gap
    direction: Direction
    horizon_months: int | None
    target_is_relative_pct: bool  # True when the RFP states the target as "+15%" rather than a level
    source_quote: str


class Constraint(Strict):
    id: str  # C-01
    kind: ConstraintKind
    text: str
    # kind-specific parameters (flat, nullable - no dicts allowed in LLM schemas)
    amount: float | None
    currency: str
    period_months: int | None
    months: int | None
    solution: str  # for excluded_solution, else ""
    metric: str  # for must_not_degrade, else ""
    threshold: float | None
    rule: str  # for accounting_rule / data_condition / other
    is_ambiguous: bool  # e.g. "keep costs reasonable"
    ambiguity_note: str
    source_quote: str


class ScopeArea(Strict):
    id: str  # S-01
    name: str
    items: list[str]
    source_quote: str


class DeliverableSpec(Strict):
    format: str  # e.g. "executive deck"
    slide_min: int | None
    slide_max: int | None
    aspect: str  # "16:9" or ""
    layout_rules: list[str]  # e.g. ["two columns per slide"]
    required_sections: list[str]  # e.g. ["implementation roadmap", "risk register", "what we will NOT do"]
    other: list[str]
    source_quote: str


class ClientProfile(Strict):
    name: str
    industry: str
    size_facts: list[str]
    problem_statement: str
    currency: str  # main reporting currency ISO code


class RFPExtraction(Strict):
    """Output of the intake stage (validated and quote-checked by code; the LLM fills its parts, never this model)."""

    client: ClientProfile
    deliverable: DeliverableSpec
    kpis: list[KPITarget]
    constraints: list[Constraint]
    scope_areas: list[ScopeArea]
    requirements: list[Requirement]
    evaluation_criteria: list[str]
    open_questions: list[str]  # things the RFP leaves undefined that we must assume or ask
    # Revision runs only, set by code (stage 01): one line per changed item plus the client's own words, so every
    # stage that reads the brief knows the client changed it. Empty (the default) for normal runs and old stored runs.
    client_changes: list[str] = Field(default_factory=list)
