"""D10 · Format — severity: major.

Rule: the number of main slides is within the RFP's slide range (8-20 if the RFP gives none), both columns of every
slide have content, and titles, bullets and cards stay within their text budgets. Appendix slides and a revision run's
code-built 'What changed' slide do not count as main slides: the ghost deck already uses the whole slide range, and
QA rework cannot remove a slide that code re-adds on every pass. Both still get the per-slide format checks.
"""

from __future__ import annotations

from rfp_engine.agent_2_strategy.stage_10_slides.schema import SlideSpec

from .index import WHAT_CHANGED_SECTION, WHAT_CHANGED_TITLE, Index, make_result
from .schema import CheckResult

DEFAULT_SLIDE_MIN, DEFAULT_SLIDE_MAX = 8, 20
MAX_TITLE_CHARS, MAX_BULLETS, MAX_BULLET_CHARS, MAX_CARDS = 140, 6, 180, 4


def _column_empty(col) -> bool:
    return not (col.bullets or col.cards or col.table is not None or col.chart is not None)


def _is_main(s: SlideSpec) -> bool:
    """Counts towards the deliverable's slide range (not an appendix slide, not the revision's 'What changed' slide)."""
    return "appendix" not in s.section.lower() and not (s.section == WHAT_CHANGED_SECTION and s.action_title == WHAT_CHANGED_TITLE)


def check_d10(idx: Index) -> CheckResult:
    """D10: slide count within the deliverable bounds; two non-empty columns; text budgets."""
    d = idx.bundle.extraction.deliverable
    lo = d.slide_min if d.slide_min is not None else (None if d.slide_max is not None else DEFAULT_SLIDE_MIN)
    hi = d.slide_max if d.slide_max is not None else (None if d.slide_min is not None else DEFAULT_SLIDE_MAX)
    note = "" if (d.slide_min or d.slide_max) else f" (RFP gives no slide count; default {DEFAULT_SLIDE_MIN}-{DEFAULT_SLIDE_MAX} assumed)"
    main = [s for s in idx.slides if _is_main(s)]
    findings: list[tuple[str, str]] = []
    if not idx.slides:
        findings.append(("deck", "no slides"))
    if (lo is not None and len(main) < lo) or (hi is not None and len(main) > hi):
        findings.append(("deck", f"{len(main)} main slides outside bounds {lo or '-'}-{hi or '-'}{note}"))
    for s in idx.slides:
        findings += _slide_format_findings(s)
    return make_result("D10", "Format", "major", findings, f"{len(main)} main slides within bounds{note}; layout and text budgets respected")


def _slide_format_findings(s: SlideSpec) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if not s.action_title.strip():
        out.append((s.id, "missing action title"))
    elif len(s.action_title) > MAX_TITLE_CHARS:
        out.append((s.id, f"action title {len(s.action_title)} chars > {MAX_TITLE_CHARS}"))
    for side in ("left", "right"):
        col = getattr(s, side)
        if _column_empty(col):
            out.append((s.id, f"{side} column is empty"))
        if len(col.bullets) > MAX_BULLETS:
            out.append((s.id, f"{side} column has {len(col.bullets)} bullets > {MAX_BULLETS}"))
        long = [i for i, b in enumerate(col.bullets) if len(b.text) > MAX_BULLET_CHARS]
        if long:
            out.append((s.id, f"{side} bullets {long} exceed {MAX_BULLET_CHARS} chars"))
        if len(col.cards) > MAX_CARDS:
            out.append((s.id, f"{side} column has {len(col.cards)} cards > {MAX_CARDS}"))
    return out
