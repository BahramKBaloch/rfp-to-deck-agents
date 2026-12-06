"""LLM extraction of the RFP: client profile, KPIs, constraints, scope areas, requirements and deliverable, each with a verbatim quote.

Flow: load text -> LLM extraction (role 'intake', prompt.md, two concurrent parts: "brief" and
"targets" - the full RFPExtraction schema exceeds the provider's strict-grammar size limit) -> normalise ids ->
verify every source_quote against the RFP -> one targeted re-ask for failing quotes only -> KPI arithmetic.
Policy for quotes that still fail: keep the item (dropping a real KPI is worse than flagging it) and record the
failure in the '01_intake_report' artifact, which the QA quote check (D2) reads.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rfp_engine.core.context import RunContext
from rfp_engine.core.llm.client import LLMError
from rfp_engine.core.schemas.common import Strict

from .loader import load_rfp_text
from .schema import IntakeBrief, IntakeTargets, KPITarget, QuoteFixes, RFPExtraction
from .verify import fix_magnitudes, kpi_arithmetic, locate_quote

STAGE = "01_intake"
AGENT = "research"


@dataclass
class QuoteCheck:
    item_id: str
    kind: str
    text: str
    quote: str
    match: str | None
    requoted: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {"item_id": self.item_id, "kind": self.kind, "text": self.text, "quote": self.quote,
                "match": self.match, "verified": self.match is not None, "requoted": self.requoted}


# --------------------------------------------------------------------------- normalisation


def _renumber(prefix: str, n: int) -> str:
    return f"{prefix}-{n:02d}"


_ISO_CURRENCY = re.compile(r"[A-Z]{3}")


def _iso(code: str, fallback: str) -> str:
    """Upper-cased ISO 4217 code, or `fallback` when the model gave a symbol ('$', '£') or nothing."""
    code = code.strip().upper()
    return code if _ISO_CURRENCY.fullmatch(code) else fallback


def normalise_extraction(ex: RFPExtraction) -> RFPExtraction:
    """Assign sequential ids (S-01, K-01, C-01, R-01), remap requirement -> scope links, tidy currencies."""
    ex = ex.model_copy(deep=True)
    ex.client.currency = ex.client.currency.strip().upper()
    client_cur = _iso(ex.client.currency, "")
    scope_map: dict[str, str] = {}
    for i, s in enumerate(ex.scope_areas, 1):
        new = _renumber("S", i)
        scope_map.setdefault(s.id, new)
        s.id = new
    for i, k in enumerate(ex.kpis, 1):
        k.id = _renumber("K", i)
        k.currency = _iso(k.currency, client_cur) if k.unit == "currency" else ""
    for i, c in enumerate(ex.constraints, 1):
        c.id = _renumber("C", i)
        c.currency = _iso(c.currency, client_cur if c.kind == "budget_cap" and c.amount is not None else "")
    for i, r in enumerate(ex.requirements, 1):
        r.id = _renumber("R", i)
        r.scope_area_id = scope_map.get(r.scope_area_id, "")
    d = ex.deliverable
    if d.slide_min is not None and d.slide_max is not None and d.slide_min > d.slide_max:
        d.slide_min, d.slide_max = d.slide_max, d.slide_min
    return ex


# --------------------------------------------------------------------------- quote verification


def _quoted_items(ex: RFPExtraction) -> list[tuple[str, str, Any]]:
    """(item_id, kind, object-with-source_quote) for every quoted item in the extraction."""
    items: list[tuple[str, str, Any]] = [("DELIVERABLE", "deliverable", ex.deliverable)]
    items += [(k.id, "kpi", k) for k in ex.kpis]
    items += [(c.id, "constraint", c) for c in ex.constraints]
    items += [(s.id, "scope_area", s) for s in ex.scope_areas]
    items += [(r.id, "requirement", r) for r in ex.requirements]
    return items


def _item_text(kind: str, obj: Any) -> str:
    if kind == "kpi":
        return f"{obj.name}: baseline {obj.baseline}, target {obj.target}"
    if kind == "scope_area":
        return f"{obj.name}: {', '.join(obj.items)}"
    if kind == "deliverable":
        return obj.format
    return obj.text


def check_quotes(ex: RFPExtraction, rfp_text: str) -> list[QuoteCheck]:
    """Locate every source_quote in the RFP text. Empty quotes count as failures."""
    return [QuoteCheck(item_id=i, kind=kind, text=_item_text(kind, obj), quote=obj.source_quote,
                       match=locate_quote(obj.source_quote, rfp_text))
            for i, kind, obj in _quoted_items(ex)]


def requote_failures(ctx: RunContext, ex: RFPExtraction, checks: list[QuoteCheck]) -> int:
    """One targeted re-ask for items whose quotes failed. Mutates `ex` and `checks`; returns the number fixed."""
    failing = [c for c in checks if c.match is None]
    if not failing:
        return 0
    payload = [{"id": c.item_id, "kind": c.kind, "item": c.text, "bad_quote": c.quote} for c in failing]
    out = ctx.llm.structured("intake", "01_intake", QuoteFixes, stage=STAGE, call_name="01_intake:requote",
                             variables={"rfp_text": ctx.rfp_text, "failing_items": payload, "part": "requote"})
    objects = {i: obj for i, _, obj in _quoted_items(ex)}
    by_id = {c.item_id: c for c in failing}
    fixed = 0
    for fix in out.fixes:
        check = by_id.get(fix.id)
        if check is None or not fix.source_quote.strip():
            continue
        match = locate_quote(fix.source_quote, ctx.rfp_text)
        if match is None:
            continue
        objects[fix.id].source_quote = fix.source_quote
        check.quote, check.match, check.requoted = fix.source_quote, match, True
        fixed += 1
    return fixed


# --------------------------------------------------------------------------- stage entry point


def extract_raw(ctx: RunContext) -> RFPExtraction:
    """Run the two extraction parts concurrently and merge them into one (un-normalised) RFPExtraction."""
    parent_span = ctx.tracer.current_span_id()

    def call(part: str, schema: type[Strict]) -> Strict:
        ctx.tracer.bind_parent(parent_span)  # keep both generations nested under the intake stage span
        return ctx.llm.structured("intake", "01_intake", schema, stage=STAGE, call_name=f"01_intake:{part}",
                                  variables={"rfp_text": ctx.rfp_text, "failing_items": [], "part": part})

    with ThreadPoolExecutor(max_workers=2) as pool:
        brief_f = pool.submit(call, "brief", IntakeBrief)
        targets_f = pool.submit(call, "targets", IntakeTargets)
        brief, targets = brief_f.result(), targets_f.result()
    return RFPExtraction(client=brief.client, deliverable=brief.deliverable.to_spec(), kpis=targets.kpis,
                         constraints=targets.constraints, scope_areas=brief.scope_areas, requirements=brief.requirements,
                         evaluation_criteria=brief.evaluation_criteria, open_questions=brief.open_questions)


def build_intake_report(ex: RFPExtraction, checks: list[QuoteCheck], requote_attempted: bool,
                        magnitude_fixes: list[str], prior_kpis: dict[str, KPITarget] | None = None) -> dict[str, Any]:
    """The '01_intake_report' artifact: quote results, arithmetic findings, magnitude fixes, open questions.

    ``prior_kpis``: in a revision run, the parent's version of each KPI the change request patched (see
    revise.patched_kpis), so the arithmetic check does not flag values the change left alone."""
    verified = sum(1 for c in checks if c.match is not None)
    d = ex.deliverable
    deliverable_notes: list[str] = []
    if d.slide_min is None and d.slide_max is None:
        deliverable_notes.append("RFP gives no slide count - deck length must be assumed and flagged")
    return {
        "quote_checks": [c.as_dict() for c in checks],
        "quotes_total": len(checks),
        "quotes_verified": verified,
        "quote_verification_rate": round(verified / len(checks), 4) if checks else 1.0,
        "unverified_item_ids": [c.item_id for c in checks if c.match is None],
        "requote_attempted": requote_attempted,
        "arithmetic_findings": kpi_arithmetic(ex, prior_kpis),
        "magnitude_fixes": magnitude_fixes,
        "open_questions": list(ex.open_questions),
        "deliverable_notes": deliverable_notes,
        "counts": {"kpis": len(ex.kpis), "constraints": len(ex.constraints), "scope_areas": len(ex.scope_areas),
                   "requirements": len(ex.requirements)},
    }


def run_intake(ctx: RunContext, parent: RFPExtraction | None = None) -> RFPExtraction:
    """Extract and verify the RFP brief; writes artifacts '01_extraction' and '01_intake_report'.

    With ``parent`` (a revision run with a change request) the parent's brief is patched instead of re-extracted."""
    if not ctx.rfp_text:
        ctx.rfp_text = load_rfp_text(Path(ctx.config.rfp_path))
    prior_kpis: dict[str, KPITarget] | None = None
    if parent is not None:
        from .revise import patched_kpis, revise_extraction

        ex = revise_extraction(ctx, parent)
        prior_kpis = patched_kpis(parent, ex)
    else:
        ctx.say(AGENT, STAGE, f"Reading the RFP ({len(ctx.rfp_text):,} characters) and extracting KPIs, constraints and scope")
        ex = normalise_extraction(extract_raw(ctx))
    checks = check_quotes(ex, ctx.rfp_text)
    failed = sum(1 for c in checks if c.match is None)
    if failed:
        ctx.say(AGENT, STAGE, f"{failed} quote(s) not found verbatim in {_quote_source(ctx)} - asking the model to re-quote just those")
        try:
            fixed = requote_failures(ctx, ex, checks)
            ctx.say(AGENT, STAGE, f"Re-quote fixed {fixed} of {failed}")
        except LLMError as e:  # the extraction itself is fine; failing quotes stay flagged in the report
            ctx.warn(AGENT, STAGE, f"Re-quote call failed ({str(e)[:160]}); {failed} quote(s) stay flagged")
    fixes = fix_magnitudes(ex)
    if fixes:
        ctx.say(AGENT, STAGE, f"Corrected {len(fixes)} number(s) the model gave without their magnitude (e.g. M, bn)")
    report = build_intake_report(ex, checks, requote_attempted=failed > 0, magnitude_fixes=fixes, prior_kpis=prior_kpis)
    ctx.store.write_artifact("01_extraction", ex)
    ctx.store.write_artifact("01_intake_report", report)
    _narrate(ctx, ex, report)
    return ex


def _quote_source(ctx: RunContext) -> str:
    """What quotes are checked against: a revision run's text also holds the client's change request."""
    return "the RFP and change request" if ctx.config.change_request else "the RFP"


def _narrate(ctx: RunContext, ex: RFPExtraction, report: dict[str, Any]) -> None:
    d = ex.deliverable
    if d.slide_min is not None and d.slide_max is not None:
        slides = f"{d.slide_min}-{d.slide_max} slides"
    elif d.slide_max is not None:
        slides = f"at most {d.slide_max} slides"
    elif d.slide_min is not None:
        slides = f"at least {d.slide_min} slides"
    else:
        slides = "slide count not specified"
    ctx.say(AGENT, STAGE,
            f"Extracted {len(ex.kpis)} KPIs, {len(ex.constraints)} constraints, {len(ex.scope_areas)} scope areas, "
            f"{len(ex.requirements)} requirements for {ex.client.name} ({ex.client.currency}); deliverable: {slides}",
            kpis=len(ex.kpis), constraints=len(ex.constraints))
    ctx.say(AGENT, STAGE,
            f"Quote check: {report['quotes_verified']}/{report['quotes_total']} verified in {_quote_source(ctx)}; "
            f"{len(report['arithmetic_findings'])} KPI arithmetic findings; {len(ex.open_questions)} open questions",
            quote_verification_rate=report["quote_verification_rate"])
    unverified = report["unverified_item_ids"]
    if unverified:
        ctx.warn(AGENT, STAGE, f"Quotes still unverified (kept, flagged): {', '.join(unverified)}", item_ids=unverified)
