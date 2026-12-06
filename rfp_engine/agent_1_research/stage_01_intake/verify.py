"""Deterministic checks on extracted text: quote location, number-in-text matching and KPI arithmetic.

These are the code half of "LLMs propose, code checks": every quote the model returns must be found in
the source, every number it reports must appear in its quote, and every stated % change is recomputed.
Used by intake (quotes against the RFP) and by the evidence pipeline (quotes against web snapshots).
"""

from __future__ import annotations

import math
import re
from typing import Literal

from rapidfuzz import fuzz

from .schema import KPITarget, RFPExtraction

FUZZY_THRESHOLD = 92.0
MIN_FUZZY_CHARS = 20  # shorter quotes must match exactly - fuzzy matching on tiny strings is meaningless

_TRANSLATE = str.maketrans({
    "‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'", "`": "'",
    "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"',
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-", "−": "-",
    "…": "...", " ": " ", "*": "",
})
_WS = re.compile(r"\s+")

_MAGNITUDE = {
    "k": 1e3, "thousand": 1e3, "tsd": 1e3, "m": 1e6, "mn": 1e6, "mm": 1e6, "million": 1e6, "mio": 1e6, "mln": 1e6,
    "b": 1e9, "bn": 1e9, "billion": 1e9, "mrd": 1e9, "mld": 1e9, "t": 1e12, "tn": 1e12, "trillion": 1e12,
}
# magnitude word after a number: English plus common continental abbreviations ('Mio.', 'Mrd.', 'mln', 'Tsd.')
_MAG = r"(?:\s?(?P<mag>thousand|million|billion|trillion|mio|mln|mrd|mld|tsd|mn|mm|bn|tn|[kmbt])(?![a-z]))?"
_NUMBER = re.compile(r"(?<![\w.])(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)" + _MAG, re.IGNORECASE)
_CHANGE = re.compile(
    r"(?P<sign>(?<![\w.%])[+\-]|\b(?:up|down|increase|decrease|reduce|reduction|cut|grow|growth|lower|raise|improve)\b"
    r"(?:\s+(?:by|of))?\s*)(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>%|pts?\b|pp\b|percentage points?|per ?cent)",
    re.IGNORECASE,
)
# continental formats, read as *extra* interpretations: '48,6' (decimal comma) and '14.200' / '1.234.567' (dotted thousands)
_DECIMAL_COMMA = re.compile(r"(?<![\w.,])(?P<num>\d+,\d{1,2})(?![\d,])" + _MAG, re.IGNORECASE)
_DOTTED_THOUSANDS = re.compile(r"(?<![\w.,])(?P<num>\d{1,3}(?:\.\d{3})+)(?!\d|[.,]\d)" + _MAG, re.IGNORECASE)
# only money and counts are written with magnitude words; '6m' next to a duration means months/minutes, not millions
RESCALE_UNITS = frozenset({"currency", "count"})
_HALVE = re.compile(r"\bhalve[ds]?\b|\bby half\b|\bin half\b", re.IGNORECASE)
_NEGATIVE_WORDS = ("-", "down", "decrease", "reduce", "reduction", "cut", "lower")


def normalise_for_match(text: str) -> str:
    """Casefold and unify quotes, dashes, markdown emphasis and whitespace so formatting can't block a match."""
    return _WS.sub(" ", text.translate(_TRANSLATE)).strip().casefold()


def locate_quote(quote: str, text: str) -> Literal["exact", "fuzzy"] | None:
    """Return 'exact' if the normalised quote is a substring of the normalised text, 'fuzzy' if
    rapidfuzz partial_ratio >= 92 (quotes of at least 20 chars only), else None."""
    nq = normalise_for_match(quote)
    if not nq:
        return None
    nt = normalise_for_match(text)
    if nq in nt:
        return "exact"
    if len(nq) >= MIN_FUZZY_CHARS and fuzz.partial_ratio(nq, nt, score_cutoff=FUZZY_THRESHOLD):
        return "fuzzy"
    return None


def quote_window(quote: str, text: str, radius: int = 800) -> str:
    """Return the text around where the quote occurs (whitespace/punctuation normalised, original case where
    possible), or '' if it cannot be located."""
    nq, nt = normalise_for_match(quote), normalise_for_match(text)
    if not nq:
        return ""
    cased = _WS.sub(" ", text.translate(_TRANSLATE)).strip()
    shown = cased if len(cased) == len(nt) else nt  # casefold can change length (e.g. 'ß'); fall back if so
    start = nt.find(nq)
    end = start + len(nq)
    if start < 0:
        align = fuzz.partial_ratio_alignment(nq, nt, score_cutoff=FUZZY_THRESHOLD)
        if align is None:
            return ""
        start, end = align.dest_start, align.dest_end
    return shown[max(0, start - radius): min(len(nt), end + radius)]


def _tokens(text: str) -> list[tuple[float, float, float]]:
    """(number as written, half a unit of its last digit, magnitude factor or 1.0) for every number in the text.

    Continental formats are added as extra readings so non-English sources still match: a decimal comma
    ('12,5 %' -> 12.5, '€48,6 Mio.' -> 48.6e6) and dotted thousands ('14.200' -> 14200)."""
    text = text.translate(_TRANSLATE)
    out = []
    for m in _NUMBER.finditer(text):
        raw = m.group("num").replace(",", "")
        decimals = len(raw.split(".", 1)[1]) if "." in raw else 0
        out.append((float(raw), 0.5 * 10 ** -decimals, _mag_factor(m.group("mag"))))
    for m in _DECIMAL_COMMA.finditer(text):
        whole, frac = m.group("num").split(",")
        out.append((float(f"{whole}.{frac}"), 0.5 * 10 ** -len(frac), _mag_factor(m.group("mag"))))
    for m in _DOTTED_THOUSANDS.finditer(text):
        out.append((float(m.group("num").replace(".", "")), 0.5, _mag_factor(m.group("mag"))))
    return out


def _mag_factor(mag: str | None) -> float:
    return _MAGNITUDE[mag.lower()] if mag else 1.0


def number_tokens(text: str) -> list[tuple[float, float]]:
    """(value, rounding tolerance) for every number in the text, both as written and scaled by any magnitude
    word: '$2.1bn' -> (2.1, 0.05) and (2.1e9, 0.05e9). The tolerance is half a unit of the last written digit."""
    out: list[tuple[float, float]] = []
    for v, tol, k in _tokens(text):
        out.append((v, tol))
        if k != 1.0:
            out.append((v * k, tol * k))
    return out


def numbers_in_text(text: str) -> list[float]:
    """Every number in the text, as written and scaled by magnitude words ('$2.1bn' -> 2.1, 2.1e9)."""
    return [v for v, _ in number_tokens(text)]


def value_in_text(value: float, text: str) -> bool:
    """True if `value` appears in `text` in any common format: 49% / 0.49 / 49 per cent / 4.9pp / $2.1bn / 2,100,000.

    A match means `value` is consistent with the written number at its written precision ('$41.2M' matches
    41,200,000 and 41,240,000 but not 41,300,000). Signs are ignored (a 'reduction of 12%' supports -12), and
    percent/fraction forms are interchangeable (x100 / x0.01).
    """
    target = abs(value)
    for n, tol in number_tokens(text):
        for f in (1.0, 100.0, 0.01):
            if abs(n * f - target) <= tol * f + 1e-9 * max(1.0, target):
                return True
    return False


def rescale_to_quote(value: float, quote: str) -> float | None:
    """If `value` matches a number in the quote only as written *without* its magnitude word (41.2 for '$41.2M'),
    return the value in full units (41_200_000); otherwise None (already consistent, or not in the quote)."""
    target = abs(value)
    toks = _tokens(quote)
    if any(abs(v * k - target) <= tol * k + 1e-9 for v, tol, k in toks):
        return None
    for v, tol, k in toks:
        if k != 1.0 and abs(v - target) <= tol + 1e-9:
            return value * k
    return None


def fix_magnitudes(ex: RFPExtraction) -> list[str]:
    """Rescale KPI baselines/targets and budget amounts the model gave without their magnitude ('$41.2M' -> 41.2).

    Only money and count KPIs are rescaled (a '6m' next to a duration is months or minutes, not millions), and
    only constraint amounts that are money (budget caps or amounts with a currency).
    Mutates `ex`; returns one note per change for the intake report.
    """
    notes: list[str] = []
    for k in ex.kpis:
        if k.unit not in RESCALE_UNITS:
            continue
        fields = ["baseline"] + ([] if k.target_is_relative_pct else ["target"])
        for f in fields:
            v = getattr(k, f)
            new = None if v is None else rescale_to_quote(v, k.source_quote)
            if new is not None:
                setattr(k, f, new)
                notes.append(f"{k.id} {f} rescaled {v:g} -> {new:,.0f} to match its quote '{k.source_quote[:80]}'")
    for c in ex.constraints:
        if c.kind != "budget_cap" and not c.currency:
            continue
        new = None if c.amount is None else rescale_to_quote(c.amount, c.source_quote)
        if new is not None:
            notes.append(f"{c.id} amount rescaled {c.amount:g} -> {new:,.0f} to match its quote '{c.source_quote[:80]}'")
            c.amount = new
    return notes


def stated_changes(quote: str) -> list[tuple[float, str]]:
    """Signed changes stated in a quote: [(+15.0, '%'), (+5.0, 'pts'), (-50.0, '%')]. 'halve' -> (-50, '%')."""
    out: list[tuple[float, str]] = []
    for m in _CHANGE.finditer(quote.translate(_TRANSLATE)):
        sign_word = m.group("sign").strip().lower()
        sign = -1.0 if sign_word.startswith(_NEGATIVE_WORDS) else 1.0
        unit = m.group("unit").lower()
        unit = "pts" if unit.startswith(("pt", "pp", "percentage")) else "%"
        out.append((sign * float(m.group("num")), unit))
    if _HALVE.search(quote):
        out.append((-50.0, "%"))
    return out


def _fmt(v: float) -> str:
    return f"{v:,.4g}" if abs(v) < 1e4 else f"{v:,.0f}"


def _stated_ok(stated: float, unit: str, b: float, t: float, kpi_unit: str) -> bool:
    """True if a stated change (+5 pts, -12 %) agrees with baseline ``b`` -> target ``t``."""
    delta = t - b
    if unit == "pts":
        return math.isclose(stated, delta, rel_tol=0.01, abs_tol=0.05)
    rel = delta / abs(b) * 100 if b else None
    return (rel is not None and math.isclose(stated, rel, abs_tol=0.6)) or (
        kpi_unit == "pct" and math.isclose(stated, delta, rel_tol=0.01, abs_tol=0.05))


def _restates_old_change(stated: float, unit: str, k: KPITarget, prior: KPITarget | None) -> bool:
    """True if a revision's quote restates the parent's change for a KPI whose target it changed.

    A change request often names the old change next to the new one ("+4 pts instead of +9 pts"); the old
    figure describes the parent's target, not this one, so it is not an inconsistency."""
    if prior is None or prior.target_is_relative_pct or prior.baseline is None or prior.target is None:
        return False
    return prior.target != k.target and _stated_ok(stated, unit, prior.baseline, prior.target, prior.unit)


def _change_findings(k: KPITarget, label: str, prior: KPITarget | None = None) -> list[str]:
    """Compare % / pts changes stated in the quote with the change implied by baseline and target."""
    b, t = k.baseline, k.target
    if b is None or t is None:
        return []
    out: list[str] = []
    if k.target_is_relative_pct:
        implied = b * (1 + t / 100)
        out.append(f"{label}: target stated as a relative change ({t:+g}%); implied target level = {_fmt(implied)} from baseline {_fmt(b)}")
        if (k.direction == "down") != (t < 0) and t != 0:
            out.append(f"{label}: direction '{k.direction}' disagrees with the sign of the relative target ({t:+g}%)")
        return out
    delta = t - b
    rel = delta / abs(b) * 100 if b else None
    if (k.direction == "up" and delta < 0) or (k.direction == "down" and delta > 0):
        out.append(f"{label}: direction '{k.direction}' disagrees with baseline {_fmt(b)} -> target {_fmt(t)}")
    for stated, unit in stated_changes(k.source_quote):
        if _stated_ok(stated, unit, b, t, k.unit) or _restates_old_change(stated, unit, k, prior):
            continue
        computed = f"{delta:+.4g} pts" if unit == "pts" else (f"{rel:+.1f}%" if rel is not None else "undefined (baseline 0)")
        out.append(f"{label}: RFP states {stated:+g}{'%' if unit == '%' else ' pts'} but baseline {_fmt(b)} -> target "
                   f"{_fmt(t)} is {computed} - numbers are inconsistent")
    return out


def _in_quote(k: KPITarget, field: str, prior: KPITarget | None) -> bool:
    """True if the KPI's value for ``field`` appears in its quote - or, when a revision left that value unchanged,
    in the parent's quote (a change-request quote states what changed and need not repeat the rest)."""
    v = getattr(k, field)
    if value_in_text(v, k.source_quote):
        return True
    return prior is not None and getattr(prior, field) == v and bool(prior.source_quote) and value_in_text(v, prior.source_quote)


def _kpi_findings(k: KPITarget, prior: KPITarget | None = None) -> list[str]:
    label = f"{k.id} {k.name}"
    out: list[str] = []
    if k.baseline is None:
        out.append(f"{label}: no baseline given - data gap (progress cannot be measured)")
    if k.target is None:
        out.append(f"{label}: no target given - data gap")
    if k.horizon_months is None:
        out.append(f"{label}: no time horizon given")
    if k.baseline is not None and k.source_quote and not _in_quote(k, "baseline", prior):
        out.append(f"{label}: baseline {_fmt(k.baseline)} does not appear in its source quote - check extraction")
    if k.target is not None and not k.target_is_relative_pct and k.source_quote and not _in_quote(k, "target", prior):
        out.append(f"{label}: target {_fmt(k.target)} does not appear in its source quote (derived value?) - check extraction")
    if k.unit == "pct" and not k.target_is_relative_pct:
        for name, v in (("baseline", k.baseline), ("target", k.target)):
            if v is not None and not 0 <= v <= 100:
                out.append(f"{label}: {name} {v:g} is outside 0-100 for a percentage KPI")
    out.extend(_change_findings(k, label, prior))
    return out


def kpi_arithmetic(ex: RFPExtraction, prior_kpis: dict[str, KPITarget] | None = None) -> list[str]:
    """Recompute every KPI's change and return human-readable findings (inconsistencies, implied values, gaps).

    ``prior_kpis`` (revision runs only): the parent brief's version of each KPI the change request patched, by id.
    A patched KPI is quoted from the change request, which need not repeat values it leaves unchanged."""
    prior_kpis = prior_kpis or {}
    out: list[str] = []
    for k in ex.kpis:
        out.extend(_kpi_findings(k, prior_kpis.get(k.id)))
    return out
