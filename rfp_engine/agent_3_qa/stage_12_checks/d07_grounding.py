"""D7 · Grounding — severity: blocker.

Rule: every claim that is not an assumption cites accepted evidence or a client-stated fact, a bullet with an unbacked
number must carry a claim, and a slide that uses assumptions shows an 'assumption' callout.
"""

from __future__ import annotations

from rfp_engine.agent_1_research.stage_06_realism.schema import Claim
from rfp_engine.agent_2_strategy.stage_10_slides.schema import SlideSpec
from rfp_engine.core.format import find_numbers

from .index import CLIENT_KINDS, Index, make_result, slide_binder, slide_claim_ids, slide_refs
from .schema import CheckResult


def _is_assumption(c: Claim) -> bool:
    return c.is_assumption or c.kind == "assumption"


def _grounded(c: Claim, idx: Index) -> bool:
    """Cites at least one accepted evidence item or a client-stated (T0) KPI / constraint / requirement."""
    return any(e in idx.accepted_evidence or idx.ids.get(e) in CLIENT_KINDS for e in c.evidence_ids)


def _uses_assumption(slide: SlideSpec, idx: Index) -> list[str]:
    used = [cid for cid in slide_claim_ids(slide) if cid in idx.claims and _is_assumption(idx.claims[cid])]
    used += [r.source for r in slide_refs(slide) if r.source.strip().upper().startswith("ASSUMPTION:")]
    return used


def check_d7(idx: Index) -> CheckResult:
    """D7: non-assumption claims rest on accepted evidence; numeric bullets are grounded; assumptions flagged."""
    findings: list[tuple[str, str]] = []
    for c in idx.bundle.claims:
        if not _is_assumption(c) and not _grounded(c, idx):
            findings.append((c.id, f"{c.kind} claim has no accepted evidence (cites {c.evidence_ids or 'nothing'})"))
    for s in idx.content_slides:
        binder = slide_binder(s, idx)
        for side in ("left", "right"):
            for i, bl in enumerate(getattr(s, side).bullets):
                unbound = [raw for raw, v in find_numbers(bl.text) if not binder.bound(raw, v)]
                if unbound and not bl.claim_ids:
                    findings.append((s.id, f"{side} bullet {i} has no claim and unbound numbers {unbound}: {bl.text[:60]!r}"))
        used = _uses_assumption(s, idx)
        if used and not any(c.kind == "assumption" for c in s.callouts):
            findings.append((s.id, f"uses assumptions {sorted(set(used))} but has no 'assumption' callout"))
    return make_result("D7", "Grounding", "blocker", findings, "All claims grounded in accepted evidence; assumptions visibly flagged")
