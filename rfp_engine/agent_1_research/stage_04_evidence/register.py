"""Evidence Register export: one row per source considered (kept AND rejected), with reasons and evidence."""

from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path
from typing import Any

from rfp_engine.core.format import value as fmt_value

from .schema import EvidenceItem, SourceCandidate

COLUMNS = [
    "source_id", "status", "tier", "publisher", "title", "url", "published_year", "found_by_question_ids", "found_via",
    "fetched", "snapshot_hash", "retrieved_at", "reject_reasons", "rationale", "evidence_ids", "evidence",
]


def _display(e: EvidenceItem) -> str:
    # evidence carries no currency code, so money is shown as a plain amount rather than with a guessed symbol
    return f"{e.value:,.0f} (money)" if e.unit == "currency" else fmt_value(e.value, e.unit)


def _evidence_line(e: EvidenceItem) -> str:
    vendor = " [vendor-reported]" if e.vendor_reported else ""
    return f"{e.id}: {e.metric} = {_display(e)} ({e.support}, quote {e.quote_match}){vendor}"


def register_rows(sources: list[SourceCandidate], evidence: list[EvidenceItem]) -> list[dict[str, Any]]:
    """Flatten sources + their evidence items into register rows (column order = COLUMNS)."""
    by_source: dict[str, list[EvidenceItem]] = {}
    for e in evidence:
        by_source.setdefault(e.source_id, []).append(e)
    rows = []
    for s in sources:
        items = by_source.get(s.id, [])
        rows.append({
            "source_id": s.id, "status": s.status, "tier": s.tier, "publisher": s.publisher, "title": s.title,
            "url": s.url, "published_year": s.published_year if s.published_year is not None else "",
            "found_by_question_ids": ";".join(s.found_by_question_ids), "found_via": s.found_via, "fetched": s.fetched,
            "snapshot_hash": s.snapshot_hash, "retrieved_at": s.retrieved_at, "reject_reasons": ";".join(s.reject_reasons),
            "rationale": s.rationale, "evidence_ids": ";".join(e.id for e in items),
            "evidence": " | ".join(_evidence_line(e) for e in items),
        })
    return rows


def write_register_csv(sources: list[SourceCandidate], evidence: list[EvidenceItem], path: Path) -> Path:
    """Write the Evidence Register CSV (one row per source, kept and rejected) and return its path."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(register_rows(sources, evidence))
    return path


def register_summary(sources: list[SourceCandidate]) -> dict[str, Any]:
    """Counts by status, by tier (accepted only and all) and by reject reason."""
    accepted = [s for s in sources if s.status == "accepted"]
    return {
        "total": len(sources),
        "by_status": dict(Counter(s.status for s in sources)),
        "accepted_by_tier": dict(sorted(Counter(s.tier for s in accepted).items())),
        "by_tier": dict(sorted(Counter(s.tier for s in sources).items())),
        "by_reason": dict(Counter(r for s in sources if s.status == "rejected" for r in s.reject_reasons).most_common()),
    }
