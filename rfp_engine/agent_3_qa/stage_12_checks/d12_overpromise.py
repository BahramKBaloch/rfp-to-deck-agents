"""D12 · Overpromise lexicon — severity: major for guarantee language, else minor.

Rule: slides use no certainty language such as 'guaranteed', 'risk-free' or 'will deliver $X' (negated uses like
'not guaranteed' are fine).
"""

from __future__ import annotations

import re

from rfp_engine.core.format import find_numbers

from .constraint_rules import normalise, slide_text_items
from .index import Index, make_result
from .schema import CheckResult

_MAJOR_TERMS = re.compile(r"\b(guarantee[sd]?|guaranteeing|risk-free|risk free)\b")
_MINOR_TERMS = re.compile(r"\b(certainly|with certainty|(?:is|are) certain|definitely|assured|no risk)\b|(?<![\d.])100%")
_WILL_DELIVER = re.compile(r"\bwill deliver\b")
_VALUE_WORDS = re.compile(r"\b(savings?|benefits?|value|uplift|roi|returns?|ebitda|profit|growth)\b")
_SOFTENERS = {"not", "no", "cannot", "never", "nor", "without", "quality"}


def _negated_before(text: str, start: int) -> bool:
    return bool(set(text[:start].split()[-3:]) & _SOFTENERS)


def overpromise_hits(text: str, allow_100pct: bool) -> list[tuple[str, str]]:
    """(severity, phrase) for certainty language in ``text`` (negated uses like 'not guaranteed' ignored)."""
    t = normalise(text)
    hits: list[tuple[str, str]] = []
    for m in _MAJOR_TERMS.finditer(t):
        if not _negated_before(t, m.start()):
            hits.append(("major", m.group(0)))
    for m in _WILL_DELIVER.finditer(t):
        if not _negated_before(t, m.start()):
            following = " ".join(t[m.end():].split()[:6])
            promises_value = bool(find_numbers(following)) or bool(_VALUE_WORDS.search(following))
            hits.append(("major" if promises_value else "minor", f"will deliver {following}".strip()))
    for m in _MINOR_TERMS.finditer(t):
        if m.group(0) == "100%" and allow_100pct:
            continue
        if not _negated_before(t, m.start()):
            hits.append(("minor", m.group(0)))
    return hits


def check_d12(idx: Index) -> CheckResult:
    """D12: no certainty language on ranges ('guaranteed', 'risk-free', 'will deliver $X', ...)."""
    allow_100 = "100%" in normalise(idx.bundle.rfp_text).replace(" %", "%")
    findings: list[tuple[str, str]] = []
    severities: set[str] = set()
    for s in idx.slides:
        for item in slide_text_items(s):
            for sev, phrase in overpromise_hits(item.text, allow_100):
                severities.add(sev)
                findings.append((s.id, f"'{phrase}' in {item.location}"))
    severity = "major" if "major" in severities else "minor"
    return make_result("D12", "Overpromise lexicon", severity, findings, "No certainty / guarantee language")
