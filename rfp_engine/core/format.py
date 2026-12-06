"""Number formatting shared by slides, UI and the number-binding check (D3)."""

from __future__ import annotations

import re

SYMBOLS = {"USD": "$", "GBP": "£", "EUR": "€", "JPY": "¥", "INR": "₹", "AUD": "A$", "CAD": "C$"}


def money(v: float, currency: str = "USD", decimals: int | None = None) -> str:
    sym = SYMBOLS.get((currency or "USD").upper(), (currency or "") + " ")
    a = abs(v)
    sign = "-" if v < 0 else ""
    if a >= 1e9:
        s, d = a / 1e9, "B"
    elif a >= 1e6:
        s, d = a / 1e6, "M"
    elif a >= 1e3:
        s, d = a / 1e3, "k"
    else:
        s, d = a, ""
    if decimals is None:
        decimals = 0 if s >= 100 else 1
    txt = f"{s:.{decimals}f}".rstrip("0").rstrip(".") if decimals else f"{s:.0f}"
    return f"{sign}{sym}{txt}{d}"


def value(v: float, unit: str, currency: str = "") -> str:
    if unit == "currency":
        return money(v, currency or "USD")
    if unit == "pct":
        return f"{v:.1f}%".replace(".0%", "%")
    if unit == "pts":
        return f"{v:+.1f} pts".replace(".0 pts", " pts")
    if unit == "days":
        return f"{v:.0f} days"
    if unit == "minutes":
        return f"{v:.1f} min".replace(".0 min", " min")
    if unit == "ratio":
        return f"{v:.1f}x"
    if unit == "count":
        return f"{v:,.0f}"
    return f"{v:,.2f}".rstrip("0").rstrip(".")


_NUM = re.compile(
    r"(?P<cur>[$£€¥₹])?\s?(?P<num>[+\-−]?\d[\d,]*(?:\.\d+)?)\s?(?P<mag>[kKmMbB](?:n|illion)?\b)?\s?(?P<unit>%|pts?\b|pp\b|x\b|days?\b|months?\b)?"
)


def find_numbers(text: str) -> list[tuple[str, float]]:
    """Extract (raw_token, normalised_value) for numbers that matter (money, %, pts, multiples).

    Plain integers without unit/currency (years, slide counts, '3 phases') are ignored.
    Money is normalised to absolute units (e.g. "$28.8M" -> 28_800_000).
    """
    out: list[tuple[str, float]] = []
    for m in _NUM.finditer(text):
        cur, num, mag, unit = m.group("cur"), m.group("num"), m.group("mag"), m.group("unit")
        if not (cur or unit or mag):
            continue
        if unit and unit.startswith("month"):
            continue
        try:
            v = float(num.replace(",", "").replace("−", "-"))
        except ValueError:
            continue
        if mag:
            k = mag[0].lower()
            v *= {"k": 1e3, "m": 1e6, "b": 1e9}[k]
        out.append((m.group(0).strip(), v))
    return out
