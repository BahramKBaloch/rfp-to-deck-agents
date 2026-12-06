"""Builds the traceability matrix (requirement -> claim -> evidence -> slide) and the CSV exports."""

from __future__ import annotations

import csv
from pathlib import Path

from rapidfuzz import fuzz

from rfp_engine.agent_1_research.stage_01_intake.schema import Requirement
from rfp_engine.agent_1_research.stage_04_evidence.schema import EvidenceItem, SourceCandidate
from rfp_engine.agent_3_qa.stage_12_checks.constraint_rules import normalise
from rfp_engine.agent_3_qa.stage_12_checks.d03_numbers import unbound_numbers
from rfp_engine.agent_3_qa.stage_12_checks.d08_coverage import requirement_slides, uncovered_requirements
from rfp_engine.core.context import ArtifactBundle

from .schema import TraceabilityMatrix, TraceRow

OUT_OF_SCOPE_MATCH = 85


def _slide_claims(bundle: ArtifactBundle) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for s in bundle.deck.slides if bundle.deck else []:
        ids = list(s.claim_ids) + [c for col in (s.left, s.right) for b in col.bullets for c in b.claim_ids]
        out[s.id] = list(dict.fromkeys(ids))
    return out


def _declared_out_of_scope(req: Requirement, bundle: ArtifactBundle) -> bool:
    items = [x for a in (bundle.solution.areas if bundle.solution else []) for x in a.out_of_scope]
    text = normalise(req.text)
    return any(req.id in item or fuzz.token_set_ratio(text, normalise(item)) >= OUT_OF_SCOPE_MATCH for item in items)


def _row(req: Requirement, bundle: ArtifactBundle, slides: set[str], slide_claims: dict[str, list[str]]) -> TraceRow:
    levers = [lv for lv in (bundle.value_model.levers if bundle.value_model else []) if req.id in lv.requirement_ids]
    lever_ids = [lv.id for lv in levers]
    inits = [i.id for a in (bundle.solution.areas if bundle.solution else []) for i in a.initiatives
             if req.id in i.requirement_ids or set(i.lever_ids) & set(lever_ids)]
    direct = [s for s in (bundle.deck.slides if bundle.deck else []) if req.id in s.requirement_ids]
    claim_ids = list(dict.fromkeys(c for s in direct for c in slide_claims.get(s.id, [])))
    claims = {c.id: c for c in bundle.claims}
    evidence = [e for c in claim_ids if c in claims for e in claims[c].evidence_ids]
    evidence += [e for lv in levers for e in lv.evidence_ids] + [e for s in direct for e in s.evidence_ids]
    evidence_ids = list(dict.fromkeys(evidence))
    if slides and (claim_ids or evidence_ids or lever_ids or inits):
        coverage = "covered"
    elif slides or lever_ids or inits:
        coverage = "partial"
    elif _declared_out_of_scope(req, bundle):
        coverage = "declared_out_of_scope"
    else:
        coverage = "gap"
    return TraceRow(requirement_id=req.id, requirement_text=req.text, claim_ids=claim_ids, evidence_ids=evidence_ids,
                    lever_ids=lever_ids, initiative_ids=inits, slide_ids=sorted(slides), coverage=coverage)


def build_traceability(bundle: ArtifactBundle) -> TraceabilityMatrix:
    """One row per requirement, plus orphan claims, unbound numbers and uncovered must-haves."""
    req_slides = requirement_slides(bundle)
    slide_claims = _slide_claims(bundle)
    rows = [_row(r, bundle, req_slides.get(r.id, set()), slide_claims) for r in bundle.extraction.requirements]
    slides_with_reqs = {s.id for s in (bundle.deck.slides if bundle.deck else []) if s.requirement_ids}
    traced = {c for sid in slides_with_reqs for c in slide_claims.get(sid, [])}
    orphans = sorted({c for ids in slide_claims.values() for c in ids} - traced)
    return TraceabilityMatrix(rows=rows, orphan_claims=orphans, unbound_numbers=unbound_numbers(bundle),
                              uncovered_requirements=uncovered_requirements(bundle))


def to_csv(m: TraceabilityMatrix, path: Path) -> None:
    """Write the matrix as CSV (list fields joined with ';')."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["requirement_id", "requirement_text", "coverage", "lever_ids", "initiative_ids", "claim_ids", "evidence_ids", "slide_ids"])
        for r in m.rows:
            w.writerow([r.requirement_id, r.requirement_text, r.coverage, ";".join(r.lever_ids), ";".join(r.initiative_ids),
                        ";".join(r.claim_ids), ";".join(r.evidence_ids), ";".join(r.slide_ids)])


REGISTER_COLUMNS = ["source_id", "evidence_id", "status", "tier", "publisher", "title", "url", "published_year", "retrieved_at",
                    "found_via", "metric", "value", "unit", "geography", "year", "quote", "quote_match", "support",
                    "vendor_reported", "reject_reasons", "rationale"]


def evidence_register_csv(sources: list[SourceCandidate], evidence: list[EvidenceItem], path: Path) -> None:
    """Evidence Register: one row per accepted evidence item, plus one row per source with no evidence (incl. rejected)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    by_source: dict[str, list[EvidenceItem]] = {}
    for e in evidence:
        by_source.setdefault(e.source_id, []).append(e)
    known = {s.id for s in sources}
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=REGISTER_COLUMNS)
        w.writeheader()
        for s in sources:
            base = {"source_id": s.id, "status": s.status, "tier": s.tier, "publisher": s.publisher, "title": s.title, "url": s.url,
                    "published_year": s.published_year or "", "retrieved_at": s.retrieved_at, "found_via": s.found_via,
                    "reject_reasons": ";".join(s.reject_reasons), "rationale": s.rationale}
            items = by_source.get(s.id, [])
            if not items:
                w.writerow(base)
            for e in items:
                w.writerow(base | _evidence_fields(e))
        for e in evidence:
            if e.source_id not in known:
                w.writerow({"source_id": e.source_id, "status": "accepted", "tier": e.tier, "publisher": e.publisher, "title": e.title,
                            "url": e.url} | _evidence_fields(e))


def _evidence_fields(e: EvidenceItem) -> dict[str, object]:
    return {"evidence_id": e.id, "metric": e.metric, "value": e.value, "unit": e.unit, "geography": e.geography,
            "year": e.year or "", "quote": e.quote, "quote_match": e.quote_match, "support": e.support,
            "vendor_reported": e.vendor_reported}
