"""Shared helpers for the stage 12 checks.

The lookup index (built once per ``run_checks`` call), the number binder that decides whether a number shown on a
slide is backed by a source, the slide helpers several checks use, and ``make_result`` that turns findings into a
``CheckResult``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from rfp_engine.agent_1_research.stage_04_evidence.schema import EvidenceItem
from rfp_engine.agent_1_research.stage_05_value_model.calc_refs import calc_catalog
from rfp_engine.agent_1_research.stage_06_realism.schema import Claim
from rfp_engine.agent_2_strategy.stage_10_slides.schema import SlideSpec
from rfp_engine.core.context import ArtifactBundle
from rfp_engine.core.format import find_numbers
from rfp_engine.core.schemas.common import NumberRef

from .constraint_rules import MAX_DETAIL_ITEMS
from .schema import CheckResult

REL_TOL = 0.005
CLIENT_KINDS = {"kpi", "constraint", "requirement"}  # client-stated (T0) items a claim may cite directly
_MAGNITUDE = {"k": 1e3, "m": 1e6, "b": 1e9}

# --------------------------------------------------------------------------- shared index


LEDGER_SECTION = "Open issues"  # section of the slide built by stage_16_finalize/open_issues.py
# section and title of the code-built 'What changed' slide of a revision run (rfp_engine/revision/diff.py); defined here
# so QA checks can recognise it without importing the revision module (which imports this one)
WHAT_CHANGED_SECTION = "Revision"
WHAT_CHANGED_TITLE = "What changed since our first proposal, and how the recommendation responds"


@dataclass
class Index:
    """Lookups computed once per ``run_checks`` call."""

    bundle: ArtifactBundle
    ids: dict[str, str] = field(default_factory=dict)
    catalog: dict[str, float] = field(default_factory=dict)
    catalog_units: dict[str, str] = field(default_factory=dict)
    evidence: dict[str, EvidenceItem] = field(default_factory=dict)
    accepted_evidence: set[str] = field(default_factory=set)
    claims: dict[str, Claim] = field(default_factory=dict)
    client_numbers: list[float] = field(default_factory=list)

    @classmethod
    def build(cls, bundle: ArtifactBundle) -> Index:
        idx = cls(bundle=bundle, ids=bundle.ids())
        entries = calc_catalog(bundle)
        idx.catalog = {c["path"]: c["value"] for c in entries}
        idx.catalog_units = {c["path"]: c["unit"] for c in entries}
        idx.evidence = {e.id: e for e in bundle.evidence}
        status = {s.id: s.status for s in bundle.sources}
        idx.accepted_evidence = {e.id for e in bundle.evidence if status.get(e.source_id, "accepted") == "accepted"}
        idx.claims = {c.id: c for c in bundle.claims}
        idx.client_numbers = _client_numbers(bundle)
        return idx

    @property
    def slides(self) -> list[SlideSpec]:
        return self.bundle.deck.slides if self.bundle.deck else []

    @property
    def content_slides(self) -> list[SlideSpec]:
        """Slides whose numbers are proposal content. The code-built 'Open issues' slide quotes the QA ledger
        verbatim (numbers included) - binding/grounding it would re-flag the very objections it discloses."""
        return [s for s in self.slides if s.section != LEDGER_SECTION]


def kpi_numbers(bundle: ArtifactBundle) -> dict[str, list[float]]:
    out: dict[str, list[float]] = {}
    for k in bundle.extraction.kpis:
        vals = [v for v in (k.baseline, k.target) if v is not None]
        if k.baseline is not None and k.target is not None:
            vals.append(k.target - k.baseline)
            if k.baseline:
                vals.append((k.target - k.baseline) / abs(k.baseline) * 100)
        out[k.id] = vals
    return out


def constraint_numbers(bundle: ArtifactBundle) -> dict[str, list[float]]:
    return {c.id: [v for v in (c.amount, c.threshold, c.months, c.period_months) if v is not None] for c in bundle.extraction.constraints}


def _client_numbers(bundle: ArtifactBundle) -> list[float]:
    """Numbers the client itself stated (KPIs, constraints, any money/%/pts figure in the RFP text)."""
    vals = [v for vs in kpi_numbers(bundle).values() for v in vs]
    vals += [v for c in bundle.extraction.constraints for v in (c.amount, c.threshold) if v is not None]
    vals += [v for _, v in find_numbers(bundle.rfp_text)]
    return vals


def make_result(check_id: str, name: str, severity: str, findings: list[tuple[str, str]], ok_detail: str) -> CheckResult:
    """Build a CheckResult from (target_id, message) findings; empty findings -> pass."""
    if not findings:
        return CheckResult(check_id=check_id, name=name, passed=True, severity=severity, target_ids=[], detail=ok_detail)
    targets = list(dict.fromkeys(t for t, _ in findings if t))
    items = [f"{t}: {m}" if t else m for t, m in findings]
    extra = len(items) - MAX_DETAIL_ITEMS
    detail = "; ".join(items[:MAX_DETAIL_ITEMS]) + (f"; (+{extra} more)" if extra > 0 else "")
    return CheckResult(check_id=check_id, name=name, passed=False, severity=severity, target_ids=targets, detail=detail)


def slide_refs(slide: SlideSpec) -> list[NumberRef]:
    return [n for col in (slide.left, slide.right) for b in col.bullets for n in b.numbers]


def slide_claim_ids(slide: SlideSpec) -> list[str]:
    ids = list(slide.claim_ids)
    ids += [cid for col in (slide.left, slide.right) for b in col.bullets for cid in b.claim_ids]
    return list(dict.fromkeys(ids))


def slide_evidence_ids(slide: SlideSpec, idx: Index) -> set[str]:
    ids = set(slide.evidence_ids)
    for cid in slide_claim_ids(slide):
        if cid in idx.claims:
            ids.update(idx.claims[cid].evidence_ids)
    ids.update(r.source for r in slide_refs(slide) if r.source in idx.evidence)
    return ids


# --------------------------------------------------------------------------- number matching


def _half_unit(raw: str) -> float:
    """Half of the last displayed digit, in absolute units ("$28.8M" -> 50_000)."""
    m = re.search(r"\d[\d,]*(?:\.(\d+))?", raw)
    decimals = len(m.group(1)) if m and m.group(1) else 0
    mag = re.search(r"\d\s?([kKmMbB])(?:n|illion)?\b", raw)
    return 0.5 * 10 ** (-decimals) * (_MAGNITUDE[mag.group(1).lower()] if mag else 1.0)


def number_matches(token_value: float, raw: str, candidate: float, *, rounding: bool = True) -> bool:
    """True if a displayed number equals ``candidate`` within 0.5% (or display rounding); signs ignored.

    A percentage token also matches a fraction (``25%`` ~ ``0.25``).
    """
    cands = [abs(candidate)]
    if "%" in raw and abs(candidate) <= 10:
        cands.append(abs(candidate) * 100)
    a = abs(token_value)
    for b in cands:
        tol = REL_TOL * max(a, b)
        if rounding:
            tol = max(tol, _half_unit(raw) * 1.0001)
        if abs(a - b) <= tol + 1e-9:
            return True
    return False


def _compact(s: str) -> str:
    return re.sub(r"\s+", "", s.replace("−", "-").replace("–", "-"))


def _in_displays(raw: str, displays: Iterable[str]) -> bool:
    pat = re.compile(r"(?<![\d.])" + re.escape(_compact(raw)) + r"(?![\d])")
    return any(pat.search(_compact(d)) for d in displays)


def _token_units(raw: str) -> set[str]:
    """Catalogue units a displayed token can stand for ("$2.8M" -> currency, "25%" -> pct/ratio, ...)."""
    t = raw.lower()
    if "%" in t:
        return {"pct", "ratio"}
    if re.search(r"\d\s?(pts?|pp)\b", t):
        return {"pts", "pct"}
    if re.search(r"\d\s?x\b", t):
        return {"ratio"}
    if re.search(r"\d\s?days?\b", t):
        return {"days", "count"}
    return {"currency", "count", "other"}


@dataclass
class Binder:
    """Allowed numbers for one slide."""

    loose: list[float]  # matched with display rounding
    strict: list[tuple[float, str]]  # (value, unit): 0.5% only and unit-compatible (large catalogue -> no slack)
    displays: list[str]

    def bound(self, raw: str, value: float) -> bool:
        if _in_displays(raw, self.displays):
            return True
        if any(number_matches(value, raw, c) for c in self.loose):
            return True
        units = _token_units(raw)
        return any(unit in units and number_matches(value, raw, c, rounding=False) for c, unit in self.strict)


def slide_binder(slide: SlideSpec, idx: Index, refs: list[NumberRef] | None = None) -> Binder:
    refs = slide_refs(slide) if refs is None else refs
    loose = [r.value for r in refs] + list(idx.client_numbers)
    for col in (slide.left, slide.right):
        if col.chart is not None:
            loose += [v * s for series in col.chart.series for v in series.values for s in (1.0, 1e3, 1e6, 1e9)]
    for eid in slide_evidence_ids(slide, idx):
        e = idx.evidence.get(eid)
        if e is not None:
            loose += [v for v in (e.value, e.range_low, e.range_high) if v is not None]
    strict = [(v, idx.catalog_units[p]) for p, v in idx.catalog.items()]
    return Binder(loose=loose, strict=strict, displays=[r.display for r in refs])
