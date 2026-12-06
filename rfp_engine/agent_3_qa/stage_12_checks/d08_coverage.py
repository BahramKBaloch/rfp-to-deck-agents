"""D8 · Coverage — severity: major.

Rule: every must-have content requirement appears on at least one slide, and every KPI has a realism verdict and
appears on a slide. Also used by the traceability matrix (stage 16) to find which slides cover which requirement.
"""

from __future__ import annotations

import re

from rapidfuzz import fuzz

from rfp_engine.agent_2_strategy.stage_10_slides.schema import SlideSpec
from rfp_engine.core.context import ArtifactBundle

from .constraint_rules import normalise, slide_text_items, tokens
from .index import Index, make_result, slide_refs
from .schema import CheckResult

UNCHECKED_REQUIREMENT_CATEGORIES = {"deliverable", "evaluation"}  # satisfied by the deck format (D10) / not slide content


def _name_on_slide(name: str, oid: str, items: list[str]) -> bool:
    """True if the object id or its name appears in the slide text items."""
    blob = normalise(" | ".join(items))
    if re.search(r"(?<![\w-])" + re.escape(oid.lower()) + r"(?![\w-])", blob):
        return True
    n = normalise(name.split("(")[0])
    if len(tokens(n)) < 2:
        return bool(n) and re.search(r"\b" + re.escape(n) + r"\b", blob) is not None
    return n in blob or any(fuzz.token_set_ratio(n, normalise(t)) >= 90 for t in items if len(tokens(t)) >= 2)


def _items_for_matching(slide: SlideSpec) -> list[str]:
    items = [i.text for i in slide_text_items(slide)]
    for col in (slide.left, slide.right):
        items += [c.title for c in col.cards]
        if col.chart is not None:
            items += col.chart.categories
    return items


def objects_on_slides(bundle: ArtifactBundle) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """(initiative id -> slide ids, lever id -> slide ids) where the object is shown by id, name or CALC ref."""
    slides = bundle.deck.slides if bundle.deck else []
    inits = [i for a in (bundle.solution.areas if bundle.solution else []) for i in a.initiatives]
    levers = bundle.value_model.levers if bundle.value_model else []
    ini_map: dict[str, set[str]] = {i.id: set() for i in inits}
    lev_map: dict[str, set[str]] = {lv.id: set() for lv in levers}
    for s in slides:
        items = _items_for_matching(s)
        calc_sources = " ".join(r.source for r in slide_refs(s))
        for i in inits:
            if _name_on_slide(i.name, i.id, items):
                ini_map[i.id].add(s.id)
        for lv in levers:
            if f"waterfall.{lv.id}." in calc_sources or _name_on_slide(lv.name, lv.id, items):
                lev_map[lv.id].add(s.id)
    return ini_map, lev_map


def requirement_slides(bundle: ArtifactBundle) -> dict[str, set[str]]:
    """Requirement id -> slides that address it directly or via an initiative / lever shown on the slide."""
    out: dict[str, set[str]] = {r.id: set() for r in bundle.extraction.requirements}
    for s in bundle.deck.slides if bundle.deck else []:
        for rid in s.requirement_ids:
            out.setdefault(rid, set()).add(s.id)
    ini_map, lev_map = objects_on_slides(bundle)
    for a in bundle.solution.areas if bundle.solution else []:
        for i in a.initiatives:
            for rid in i.requirement_ids:
                out.setdefault(rid, set()).update(ini_map.get(i.id, set()))
    for lv in bundle.value_model.levers if bundle.value_model else []:
        for rid in lv.requirement_ids:
            out.setdefault(rid, set()).update(lev_map.get(lv.id, set()))
    return out


def uncovered_requirements(bundle: ArtifactBundle) -> list[str]:
    """Must-have content requirements that appear on no slide."""
    slides = requirement_slides(bundle)
    return [r.id for r in bundle.extraction.requirements
            if r.must_have and r.category not in UNCHECKED_REQUIREMENT_CATEGORIES and not slides.get(r.id)]


def _kpi_on_slide(kpi_id: str, name: str, slide: SlideSpec) -> bool:
    sources = [r.source for r in slide_refs(slide)] + [c.chart.data_source for c in (slide.left, slide.right) if c.chart]
    if any(src == kpi_id or src.startswith(f"CALC:kpi.{kpi_id}.") for src in sources):
        return True
    if kpi_id in slide.requirement_ids or kpi_id in slide.claim_ids:
        return True
    return _name_on_slide(name, kpi_id, _items_for_matching(slide))


def check_d8(idx: Index) -> CheckResult:
    """D8: every must-have requirement is on a slide; every KPI has a realism verdict and appears on a slide."""
    b = idx.bundle
    findings = [(rid, "must-have requirement not addressed on any slide") for rid in uncovered_requirements(b)]
    verdicts = {r.kpi_id for r in b.realism}
    for k in b.extraction.kpis:
        if k.id not in verdicts:
            findings.append((k.id, f"KPI '{k.name}' has no target-realism verdict"))
        if not any(_kpi_on_slide(k.id, k.name, s) for s in idx.slides):
            findings.append((k.id, f"KPI '{k.name}' appears on no slide"))
    skipped = sorted(r.id for r in b.extraction.requirements if r.category in UNCHECKED_REQUIREMENT_CATEGORIES and r.must_have)
    ok = "All must-have requirements and KPIs covered" + (f" (deliverable/evaluation requirements {skipped} checked via D10)" if skipped else "")
    return make_result("D8", "Coverage", "major", findings, ok)
