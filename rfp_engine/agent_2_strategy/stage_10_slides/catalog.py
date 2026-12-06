"""The number catalog: the closed list of numbers a slide may show.

``number_catalog(bundle)`` collects client KPI and constraint values, accepted evidence, values computed by
the value engine (``CALC:`` paths) and the numbers in our re-based targets. The slide writer may only use
these; code drops anything else. The ghost deck (stage 09) and the QA checks use the same matching rules.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from rfp_engine.agent_1_research.stage_05_value_model.calc_refs import calc_catalog
from rfp_engine.core.format import find_numbers
from rfp_engine.core.format import value as fmt_value

if TYPE_CHECKING:
    from rfp_engine.agent_1_research.stage_01_intake.schema import KPITarget
    from rfp_engine.agent_1_research.stage_04_evidence.schema import EvidenceItem
    from rfp_engine.core.context import ArtifactBundle

REL_TOL = 0.005  # numbers match within 0.5% (same tolerance as the D3 number-binding check)
ID_TOKEN = re.compile(r"\b(?:[A-Z]{1,6}-)+[A-Z0-9]*\d[A-Z0-9]*\b|\b[A-Z]{2,6}-[A-Z][A-Z0-9-]*\b")
CURRENCY_SYMBOL = re.compile(r"[$£€¥₹]")
RANGE_DASH = re.compile(r"(?<=\d)\s?[-–]\s?(?=[$£€¥₹]?\d)")  # "94-95%" is a range, not a negative 95%
# "+2 to +4 pts" -> "+2 pts to +4 pts": the unit written once applies to both ends of a range
BARE_RANGE_START = re.compile(r"(?<![\d.,$£€¥₹])([+\-−]?\d[\d,]*(?:\.\d+)?)(\s+to\s+[+\-−]?\d[\d,]*(?:\.\d+)?\s?)(%|pts?\b|pp\b)")




def _entry(source: str, v: float, unit: str, currency: str, label: str) -> dict[str, Any]:
    return {"source": source, "value": float(v), "unit": unit, "display": fmt_value(float(v), unit, currency), "label": label}


def _kpi_entries(k: KPITarget, currency: str) -> list[dict[str, Any]]:
    cur = k.currency or currency
    out = []
    if k.baseline is not None:
        out.append(_entry(k.id, k.baseline, k.unit, cur, f"{k.name} baseline (client)"))
    if k.target is not None:
        unit = "pct" if k.target_is_relative_pct else k.unit
        label = f"{k.name} target change (client)" if k.target_is_relative_pct else f"{k.name} target (client)"
        out.append(_entry(k.id, k.target, unit, cur, label))
    return out


def _evidence_entries(e: EvidenceItem, currency: str) -> list[dict[str, Any]]:
    label = f"{e.metric} ({e.publisher}, {e.year or 'n.d.'})"
    out = [_entry(e.id, e.value, e.unit, currency, label)]
    for bound, v in (("low", e.range_low), ("high", e.range_high)):
        if v is not None and abs(v - e.value) > 1e-12:
            out.append(_entry(e.id, v, e.unit, currency, f"{label} range {bound}"))
    return out


def token_unit(raw: str) -> str:
    """Catalog unit implied by a number token from ``find_numbers`` (e.g. "$7.5M" -> currency, "+2 pts" -> pts)."""
    if CURRENCY_SYMBOL.search(raw):
        return "currency"
    if raw.endswith("%"):
        return "pct"
    if re.search(r"(pts?|pp)$", raw):
        return "pts"
    if raw.endswith("x"):
        return "ratio"
    if re.search(r"days?$", raw):
        return "days"
    return "other"


def _realism_entries(bundle: ArtifactBundle) -> list[dict[str, Any]]:
    """Numbers in our re-based targets and achievable ranges, sourced as flagged assumptions (our judgement)."""
    names = {k.id: k.name for k in bundle.extraction.kpis}
    out = []
    for r in bundle.realism:
        for field, text in (("recommended target", r.recommended_target), ("achievable range", r.achievable_range)):
            for raw, v in find_numbers(normalise_ranges(strip_ids(text))):
                out.append({"source": f"ASSUMPTION:realism.{r.kpi_id}", "value": v, "unit": token_unit(raw), "display": raw,
                            "label": f"{names.get(r.kpi_id, r.kpi_id)} {field} (our judgement - flag as assumption)"})
    return out


def normalise_ranges(text: str) -> str:
    """Make both ends of a range readable as numbers: "94-95%" -> "94% to 95%", "+2 to +4 pts" -> "+2 pts to +4 pts"."""
    text = RANGE_DASH.sub(" to ", text)
    return BARE_RANGE_START.sub(lambda m: f"{m.group(1)}{'' if m.group(3) == '%' else ' '}{m.group(3)}{m.group(2)}{m.group(3)}", text)


def _constraint_entries(c: Any, currency: str) -> list[dict[str, Any]]:
    """Constraint amount and threshold (the typed parameters a NumberRef to a C-id can be checked against)."""
    out = []
    if c.amount is not None:
        out.append(_entry(c.id, c.amount, "currency", c.currency or currency, f"{c.kind.replace('_', ' ')}: {c.text}"))
    if c.threshold is not None:
        out.append(_entry(c.id, c.threshold, "other", currency, f"threshold: {c.text}"))
    return out


def number_catalog(bundle: ArtifactBundle) -> list[dict[str, Any]]:
    """Every number a slide may cite: ``[{source, value, unit, display, label}]``.

    Sources: client KPIs (``K-``), client constraints with amounts (``C-``), accepted evidence (``EV-``),
    computed values (``CALC:`` paths from ``calc_catalog``) and the numbers in our re-based targets /
    achievable ranges (``ASSUMPTION:realism.<KPI id>``). Duplicates (same source and display) are removed.
    """
    ex = bundle.extraction
    cur = ex.client.currency or "USD"
    items: list[dict[str, Any]] = []
    for k in ex.kpis:
        items.extend(_kpi_entries(k, cur))
    for c in ex.constraints:
        items.extend(_constraint_entries(c, cur))
    for e in bundle.evidence:
        items.extend(_evidence_entries(e, cur))
    for c in calc_catalog(bundle):
        items.append({"source": c["path"], "value": c["value"], "unit": c["unit"], "display": c["display"], "label": c["label"]})
    items.extend(_realism_entries(bundle))
    seen: set[tuple[str, str]] = set()
    out = []
    for it in items:
        key = (it["source"], it["display"])
        if key not in seen:
            seen.add(key)
            out.append(it)
    return out


def values_match(a: float, b: float) -> bool:
    """True when two numbers agree within the D3 tolerance (0.5% relative, exact for zero)."""
    if a == b:
        return True
    return abs(a - b) <= REL_TOL * max(abs(a), abs(b))


def rounding_tolerance(raw: str) -> float:
    """Half a unit of the last digit shown in a token, e.g. "$7.7M" -> 50,000; "27%" -> 0.5."""
    m = re.search(r"\d[\d,]*(?:\.(\d+))?\s?([kKmMbB])?", raw)
    if not m:
        return 0.0
    decimals = len(m.group(1) or "")
    scale = {"k": 1e3, "m": 1e6, "b": 1e9}.get((m.group(2) or "").lower(), 1.0)
    return 0.5 * 10 ** -decimals * scale


def shown_matches(raw: str, shown: float, true: float) -> bool:
    """A displayed number matches a true value (sign-insensitive) within 0.5% or its own display rounding."""
    a, b = abs(shown), abs(true)
    return values_match(a, b) or abs(a - b) <= rounding_tolerance(raw) + 1e-9


def uncatalogued_numbers(text: str, catalog: list[dict[str, Any]], client_values: tuple[float, ...] = ()) -> list[str]:
    """Number tokens in ``text`` that match no catalog entry (display or value) and no client-stated value."""
    out = []
    for raw, v in find_numbers(strip_ids(text)):
        known = any(raw == c["display"] or shown_matches(raw, v, c["value"]) for c in catalog)
        if not known and not any(values_match(abs(v), abs(c)) for c in client_values):
            out.append(raw)
    return out


def strip_ids(text: str) -> str:
    """Remove artifact ids (K-03, EV-001, POOL-WASTE ...) so their digits are not read as numbers."""
    return ID_TOKEN.sub(" ", text)


def catalog_brief(catalog: list[dict[str, Any]]) -> str:
    """One line per catalog entry: ``source | display | value | unit | label``."""
    return "\n".join(f"{c['source']} | {c['display']} | {c['value']:g} | {c['unit']} | {c['label']}" for c in catalog)
