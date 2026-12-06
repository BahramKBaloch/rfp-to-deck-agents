"""D11 · Source quality — severity: major.

Rule: a lever may be sized only on strong sources (tier T1/T2, or at least two independent publishers) unless it is
marked as an assumption, and weaker sources (vendor-reported, T3, T4) may appear on a slide only with a
'vendor_reported' callout.
"""

from __future__ import annotations

from rfp_engine.agent_1_research.stage_04_evidence.schema import EvidenceItem

from .index import CLIENT_KINDS, Index, make_result, slide_claim_ids, slide_refs
from .schema import CheckResult

STRONG_TIERS = {"T0", "T1", "T2"}


def _strong_enough(evs: list[EvidenceItem]) -> bool:
    return any(e.tier in STRONG_TIERS for e in evs) or len({e.publisher.strip().lower() for e in evs if e.tier != "T4"}) >= 2


def _vendor_only(evs: list[EvidenceItem]) -> bool:
    return bool(evs) and all(e.vendor_reported or e.tier == "T3" for e in evs)


def check_d11(idx: Index) -> CheckResult:
    """D11: tier rules. Only T1/T2 (or >=2 independent publishers) may DRIVE the business case; weaker sources may
    appear on a slide only as disclosed context (a 'vendor_reported' callout), never silently."""
    findings: list[tuple[str, str]] = []
    vm = idx.bundle.value_model
    for lv in (vm.levers if vm else []):
        evs = [idx.evidence[e] for e in lv.evidence_ids if e in idx.evidence]
        client_backed = any(idx.ids.get(e) in CLIENT_KINDS for e in lv.evidence_ids)
        if evs and not lv.is_assumption and not client_backed and not _strong_enough(evs):
            findings.append((lv.id, (f"lever {lv.id} is sized on weak evidence ({', '.join(e.id for e in evs)}: no T1/T2 source, "
                                     "fewer than 2 independent publishers) but is not marked as an assumption")))
    for s in idx.slides:
        disclosed = any(c.kind == "vendor_reported" for c in s.callouts)
        if disclosed:
            continue  # weak sources shown as labelled context are allowed; they cannot drive levers (checked above)
        for cid in slide_claim_ids(s):
            c = idx.claims.get(cid)
            if c is None or c.kind != "benchmark":
                continue
            evs = [idx.evidence[e] for e in c.evidence_ids if e in idx.evidence]
            client_backed = any(idx.ids.get(e) in CLIENT_KINDS for e in c.evidence_ids)
            if not client_backed and not _strong_enough(evs):
                findings.append((s.id, (f"benchmark {cid} rests on neither a T1/T2 source nor 2 independent publishers "
                                        "and the slide does not disclose it (no 'vendor_reported' callout)")))
            if _vendor_only(evs):
                findings.append((s.id, f"benchmark {cid} is vendor-reported only but the slide has no 'vendor_reported' callout"))
        for r in slide_refs(s):
            e = idx.evidence.get(r.source.strip())
            if e is not None and e.tier == "T4":
                findings.append((s.id, f"'{r.display}' is sourced to press/blog evidence {e.id} (T4 is context only; disclose it with a callout)"))
            elif e is not None and (e.vendor_reported or e.tier == "T3"):
                findings.append((s.id, f"'{r.display}' uses vendor evidence {e.id} without a 'vendor_reported' callout"))
    return make_result("D11", "Source quality", "major", findings, "Benchmark tier rules satisfied")
