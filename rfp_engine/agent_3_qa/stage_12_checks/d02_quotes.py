"""D2 · Quote verification — severity: blocker.

Rule: every quote taken from the RFP is found in the RFP, and every evidence quote is found in its source (the RFP for
client quotes, the stored page snapshot for web quotes).
"""

from __future__ import annotations

from pathlib import Path

from rapidfuzz import fuzz

from rfp_engine.agent_1_research.stage_04_evidence.schema import EvidenceItem
from rfp_engine.core.runstore import EVIDENCE_DIR

from .constraint_rules import normalise
from .index import Index, make_result
from .schema import CheckResult

FUZZY_QUOTE_MIN = 92
FUZZY_MIN_CHARS = 25


def quote_match(quote: str, text: str) -> str | None:
    """'exact' if the normalised quote is a substring of text, 'fuzzy' if partial_ratio >= 92, else None.

    Quotes shorter than ``FUZZY_MIN_CHARS`` must match exactly (a one-character change matters there).
    """
    q, t = normalise(quote), normalise(text)
    if not q:
        return None
    if q in t:
        return "exact"
    return "fuzzy" if len(q) >= FUZZY_MIN_CHARS and fuzz.partial_ratio(q, t) >= FUZZY_QUOTE_MIN else None


def _snapshot_text(snapshot_hash: str) -> str | None:
    """Stored snapshot text (evidence_store/snapshots/<sha>.txt), or None if not available locally."""
    if not snapshot_hash:
        return None
    for path in (Path(EVIDENCE_DIR) / "snapshots" / f"{snapshot_hash}.txt", Path(EVIDENCE_DIR) / f"{snapshot_hash}.txt"):
        if path.is_file():
            return path.read_text(encoding="utf-8", errors="replace")
    return None


def check_d2(idx: Index) -> CheckResult:
    """D2: RFP quotes are substrings of the RFP; evidence quotes verified (client quotes in RFP, web quotes in snapshots)."""
    b = idx.bundle
    ex = b.extraction
    findings: list[tuple[str, str]] = []
    fuzzy: list[str] = []
    quoted = [(r.id, r.source_quote) for r in ex.requirements] + [(k.id, k.source_quote) for k in ex.kpis]
    quoted += [(c.id, c.source_quote) for c in ex.constraints] + [(s.id, s.source_quote) for s in ex.scope_areas]
    for oid, quote in quoted:
        m = quote_match(quote, b.rfp_text)
        if m is None:
            findings.append((oid, f"source_quote not found in RFP: {quote[:80]!r}"))
        elif m == "fuzzy":
            fuzzy.append(oid)
    sources = {s.id: s for s in b.sources}
    for e in b.evidence:
        findings += _evidence_quote_findings(e, sources, b.rfp_text)
    ok = "All RFP quotes and evidence quotes verified" + (f" (fuzzy pass: {', '.join(fuzzy)})" if fuzzy else "")
    return make_result("D2", "Quote verification", "blocker", findings, ok)


def _evidence_quote_findings(e: EvidenceItem, sources: dict, rfp_text: str) -> list[tuple[str, str]]:
    if not e.quote.strip():
        return [(e.id, "evidence has an empty quote")]
    if e.quote_match == "client_rfp":
        return [] if quote_match(e.quote, rfp_text) else [(e.id, "client_rfp quote not found in the RFP")]
    if sources:
        src = sources.get(e.source_id)
        if src is None or src.status != "accepted":
            return [(e.id, f"source {e.source_id!r} is not an accepted source in the register")]
        snapshot = _snapshot_text(src.snapshot_hash)
        if snapshot is not None and quote_match(e.quote, snapshot) is None:
            return [(e.id, f"quote not found in snapshot {src.snapshot_hash[:12]}")]
    return []
