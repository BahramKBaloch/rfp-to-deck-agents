"""Stage 04 schemas: candidate sources, screening and extraction replies, and accepted evidence."""

from __future__ import annotations

from typing import Literal

from rfp_engine.core.schemas.common import Strict, Unit

Tier = Literal["T0", "T1", "T2", "T3", "T4"]
# T0 client RFP · T1 industry body / academic / statistics agency · T2 consultancy / analyst
# T3 vendor (vendor-reported, haircut) · T4 press / blog (context only)

RejectReason = Literal[
    "off_topic",
    "wrong_metric_definition",
    "wrong_geography_or_segment",
    "stale",
    "vendor_only_no_baseline",
    "quote_not_found",
    "number_not_in_quote",
    "unsupported_by_source",
    "paywalled_or_unfetchable",
    "duplicate",
    "low_tier_only",
    "prompt_injection_detected",
]


# ---- LLM reply (internal to this stage) ----


class ScreenDraft(Strict):
    """LLM screening verdict for one candidate (code adds fetch/quote facts)."""

    tier: Tier
    publisher: str
    published_year: int | None
    relevant_question_ids: list[str]
    accept: bool
    reject_reasons: list[RejectReason]
    rationale: str


class BenchmarkDraft(Strict):
    """LLM-extracted benchmark figure from one snapshot, with a verbatim quote to be verified by code."""

    question_id: str
    metric: str
    definition: str
    value: float
    unit: Unit
    value_is_range_low: float | None
    value_is_range_high: float | None
    geography: str
    year: int | None
    segment: str
    quote: str  # verbatim from the source text
    caveats: str


class BenchmarkDrafts(Strict):
    records: list[BenchmarkDraft]


class SupportVerdict(Strict):
    verdict: Literal["supported", "partial", "unsupported"]
    rationale: str


# ---- Output (handed to other stages) ----


class SourceCandidate(Strict):
    """Every URL the system considered - accepted or not. The Evidence Register is built from these."""

    id: str  # SRC-001
    url: str
    title: str
    publisher: str
    found_by_question_ids: list[str]
    found_via: Literal["web_search", "seed", "cache", "client"]
    fetched: bool
    snapshot_hash: str  # sha256 of the stored text ("" if not fetched)
    retrieved_at: str  # ISO timestamp
    published_year: int | None
    tier: Tier
    status: Literal["accepted", "rejected", "pending"]
    reject_reasons: list[RejectReason]
    rationale: str  # one line, human readable


class EvidenceItem(Strict):
    """An accepted, verified piece of evidence. Built by code; the only thing claims may cite."""

    id: str  # EV-001
    source_id: str  # SRC-###
    url: str
    title: str
    publisher: str
    tier: Tier
    question_id: str
    metric: str
    definition: str
    value: float
    unit: Unit
    range_low: float | None
    range_high: float | None
    geography: str
    year: int | None
    segment: str
    quote: str
    quote_match: Literal["exact", "fuzzy", "client_rfp"]
    support: Literal["supported", "partial"]
    caveats: str
    vendor_reported: bool
