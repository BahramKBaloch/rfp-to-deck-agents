"""D3 · Number binding — severity: major.

Rule: every number shown on a content slide is backed by a cited number, a client number, a chart value or an evidence
value, and a cited number equals the value of the source it cites.
"""

from __future__ import annotations

from rfp_engine.core.context import ArtifactBundle
from rfp_engine.core.format import find_numbers
from rfp_engine.core.schemas.common import NumberRef

from .constraint_rules import slide_text_items
from .index import Index, constraint_numbers, kpi_numbers, make_result, number_matches, slide_binder, slide_refs
from .schema import CheckResult

_SCALES = (1.0, 1e3, 1e6, 1e9, 1e-3, 1e-6, 1e-9)


def unbound_numbers(bundle: ArtifactBundle) -> list[str]:
    """Every number token on a slide that matches no NumberRef / client number / chart value / evidence value."""
    return [f"{sid}: '{raw}' ({loc})" for sid, raw, loc in _unbound(Index.build(bundle))]


def _unbound(idx: Index) -> list[tuple[str, str, str]]:
    out: list[tuple[str, str, str]] = []
    deck = idx.bundle.deck
    if deck is not None and idx.content_slides:
        # the deck title is printed on the cover: bind it like the cover's own text (a stale headline is a real defect)
        cover = min(idx.content_slides, key=lambda s: s.order)
        binder = slide_binder(cover, idx)
        for loc, text in (("deck.title", deck.title), ("deck.subtitle", deck.subtitle)):
            out += [(cover.id, raw, loc) for raw, value in find_numbers(text or "") if not binder.bound(raw, value)]
    for slide in idx.content_slides:
        binder = slide_binder(slide, idx)
        for item in slide_text_items(slide):
            for raw, value in find_numbers(item.text):
                if not binder.bound(raw, value):
                    out.append((slide.id, raw, item.location))
    return out


def _miscited(ref: NumberRef, idx: Index) -> bool:
    """A NumberRef citing evidence / a KPI / a constraint whose value is not that source's value."""
    src = ref.source.strip()
    kind = idx.ids.get(src)
    if kind == "evidence":
        e = idx.evidence[src]
        cands = [v for v in (e.value, e.range_low, e.range_high) if v is not None]
    elif kind == "kpi":
        cands = kpi_numbers(idx.bundle).get(src, [])
    elif kind == "constraint":
        cands = constraint_numbers(idx.bundle).get(src, [])
    else:
        return False
    if any(number_matches(ref.value * s, ref.display, c, rounding=False) for c in cands for s in _SCALES):
        return False
    shown = find_numbers(ref.display)
    return not any(number_matches(v, raw, c) for raw, v in shown for c in cands)


def check_d3(idx: Index) -> CheckResult:
    """D3: every money / % / pts / x token on a slide is bound to a NumberRef, client number, chart or evidence value."""
    findings = [(sid, f"unbound number '{raw}' in {loc}") for sid, raw, loc in _unbound(idx)]
    for s in idx.content_slides:
        findings += [(s.id, f"'{r.display}' (value {r.value:g}) does not match its cited source {r.source}")
                     for r in slide_refs(s) if _miscited(r, idx)]
    return make_result("D3", "Number binding", "major", findings, "Every number on every slide is bound to a source")
