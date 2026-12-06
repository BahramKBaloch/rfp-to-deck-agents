"""Verify extracted benchmark records: code checks first, then an LLM entailment judge.

1. The quote must be located in the stored snapshot (exact, then fuzzy >= 92)  -> else 'quote_not_found'
2. The value must appear in the quote (49% / 0.49 / 49 per cent / 4.9pp / $2.1bn)   -> else 'number_not_in_quote'
3. Judge (role 'judge', prompt_judge.md) on the passage around the quote     -> 'unsupported' rejects
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from rfp_engine.agent_1_research.stage_01_intake.verify import locate_quote, quote_window, value_in_text
from rfp_engine.core.context import RunContext

from .schema import BenchmarkDraft, RejectReason, SupportVerdict

STAGE = "04_evidence"
STEP = "verify"
PASSAGE_RADIUS = 700


@dataclass
class RecordCheck:
    """Outcome of verifying one record. `reason` is None when the record survived."""

    record: BenchmarkDraft
    quote_match: Literal["exact", "fuzzy"] | None
    verdict: SupportVerdict | None
    reason: RejectReason | None

    @property
    def ok(self) -> bool:
        return self.reason is None


def code_check(record: BenchmarkDraft, snapshot_text: str) -> tuple[Literal["exact", "fuzzy"] | None, RejectReason | None]:
    """Deterministic checks: quote located in the snapshot, value present in the quote."""
    match = locate_quote(record.quote, snapshot_text)
    if match is None:
        return None, "quote_not_found"
    if not value_in_text(record.value, record.quote):
        return match, "number_not_in_quote"
    return match, None


def judge_support(ctx: RunContext, record: BenchmarkDraft, snapshot_text: str) -> SupportVerdict:
    """LLM entailment check of a record against the passage surrounding its quote."""
    passage = quote_window(record.quote, snapshot_text, radius=PASSAGE_RADIUS) or record.quote
    return ctx.llm.structured("judge", "04_evidence.judge", SupportVerdict, stage=STAGE, step=STEP, call_name="04_evidence.judge",
                              variables={"record": record, "passage": passage})


def verify_record(ctx: RunContext, record: BenchmarkDraft, snapshot_text: str) -> RecordCheck:
    """Run the code checks and, if they pass, the judge. The judge is skipped for records code already rejected."""
    match, reason = code_check(record, snapshot_text)
    if reason is not None:
        return RecordCheck(record=record, quote_match=match, verdict=None, reason=reason)
    verdict = judge_support(ctx, record, snapshot_text)
    reason = "unsupported_by_source" if verdict.verdict == "unsupported" else None
    return RecordCheck(record=record, quote_match=match, verdict=verdict, reason=reason)
