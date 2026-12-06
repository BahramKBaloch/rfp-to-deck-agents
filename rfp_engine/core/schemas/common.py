"""Shared primitives used across all schemas.

Conventions
-----------
* Every artifact has a stable string ``id`` with a type prefix (``R-``, ``K-``, ``C-``, ``EV-``, ``CL-``,
  ``LV-``, ``SL-`` ...). IDs are the backbone of traceability (requirement -> claim -> evidence -> slide).
* Schemas whose name ends in ``Draft`` are **LLM-facing**: flat, every field required, few nullable
  fields, no dicts (provider structured-output limits). Code turns drafts into full records.
* Money is always stored as a plain float in the RFP's own currency, with the ISO code alongside.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator

Unit = Literal["currency", "pct", "pts", "count", "days", "minutes", "ratio", "score", "other"]
Direction = Literal["up", "down"]
Confidence = Literal["high", "medium", "low"]
# shared by checks (stage 12), critiques (stage 13) and the objection ledger (stage 14)
Severity = Literal["blocker", "major", "minor"]
ObjectionCategory = Literal[
    "hallucination",
    "evidence",
    "logic",
    "scope",
    "overpromise",
    "double_count",
    "constraint",
    "clarity",
    "format",
]


class Strict(BaseModel):
    """Base for all schemas: forbid unknown fields so drift is caught early."""

    model_config = ConfigDict(extra="forbid")


class Range3(Strict):
    """A low / base / high estimate. Every modelled number is a range, never a point."""

    low: float
    base: float
    high: float

    @model_validator(mode="after")
    def _ordered(self) -> Range3:
        if not (self.low <= self.base <= self.high):
            # tolerate LLM ordering mistakes by sorting rather than failing hard
            lo, ba, hi = sorted([self.low, self.base, self.high])
            object.__setattr__(self, "low", lo)
            object.__setattr__(self, "base", ba)
            object.__setattr__(self, "high", hi)
        return self

    def scale(self, k: float) -> Range3:
        return Range3(low=self.low * k, base=self.base * k, high=self.high * k)


class NumberRef(Strict):
    """A number shown to the reader, bound to where it came from.

    ``source`` is one of:
      * ``EV-###``            an accepted evidence item
      * ``K-###`` / ``C-###`` a client-stated KPI or constraint (tier T0)
      * ``CALC:<path>``       a value computed by the value engine, e.g. ``CALC:business_case.roi_3y.base``
      * ``ASSUMPTION:<id>``   an explicit, flagged assumption
    """

    value: float
    unit: Unit
    display: str  # exactly how it appears on the slide, e.g. "$28.8M" or "+5 pts"
    source: str
