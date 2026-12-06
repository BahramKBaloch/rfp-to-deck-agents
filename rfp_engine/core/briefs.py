"""Briefs: short, readable text versions of the artifacts, used as prompt variables.

Each ``*_brief`` helper turns a typed artifact into compact text so prompts stay well under budget and the
model sees ids next to every fact it may cite. ``bundle_briefs`` returns all of them at once with the same keys
for every strategy and QA prompt. The output of these functions is part of the LLM request: do not change it
casually (it changes every cached LLM call).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .format import value as fmt_value

if TYPE_CHECKING:
    from rfp_engine.agent_1_research.stage_01_intake.schema import KPITarget, RFPExtraction
    from rfp_engine.agent_1_research.stage_02_constraints.schema import ConstraintReview
    from rfp_engine.agent_1_research.stage_03_issue_tree.schema import IssueTree
    from rfp_engine.agent_1_research.stage_04_evidence.schema import EvidenceItem
    from rfp_engine.agent_1_research.stage_05_value_model.schema import BusinessCase, ValueModelDraft
    from rfp_engine.agent_1_research.stage_06_realism.schema import Claim, TargetRealism
    from rfp_engine.agent_2_strategy.stage_07_storyline.schema import Storyline
    from rfp_engine.agent_2_strategy.stage_08_solution.schema import SolutionPlan
    from rfp_engine.agent_2_strategy.stage_10_slides.schema import Column, DeckSpec, SlideSpec
    from rfp_engine.agent_3_qa.stage_14_gate.schema import Objection

    from .context import ArtifactBundle



def kpi_change(k: KPITarget, currency: str) -> str:
    """Required change for a KPI in words, computed in code (never by the model)."""
    cur = k.currency or currency
    horizon = f" in {k.horizon_months} months" if k.horizon_months else " (no horizon stated)"
    if k.target is not None and k.target_is_relative_pct:
        if k.baseline is None:
            return f"{k.target:+.1f}% relative{horizon} (baseline not stated, so the implied level is unknown)"
        level = k.baseline * (1 + k.target / 100)
        return f"{k.target:+.1f}% relative (implied level {fmt_value(level, k.unit, cur)}){horizon}"
    if k.baseline is None or k.target is None:
        missing = [n for n, v in (("baseline", k.baseline), ("target", k.target)) if v is None]
        return f"cannot compute: {' and '.join(missing)} not stated"
    delta = k.target - k.baseline
    pct = f", {delta / abs(k.baseline) * 100:+.1f}% relative" if k.baseline else ""
    if k.unit in ("pct", "pts"):  # a change in a percentage or a points score is stated in points
        return f"{delta:+.1f} pts{pct}{horizon}"
    return f"{'+' if delta >= 0 else '-'}{fmt_value(abs(delta), k.unit, cur)}{pct}{horizon}"


def _kpi_line(k: KPITarget, currency: str) -> str:
    cur = k.currency or currency
    base = fmt_value(k.baseline, k.unit, cur) if k.baseline is not None else "NOT STATED"
    if k.target is None:
        tgt = "NOT STATED"
    elif k.target_is_relative_pct:
        tgt = f"{k.target:+g}% vs baseline"
    else:
        tgt = fmt_value(k.target, k.unit, cur)
    return (f"- {k.id} {k.name} [unit {k.unit}{' ' + cur if k.unit == 'currency' else ''}, direction {k.direction}] "
            f"baseline {base} -> target {tgt} | required change: {kpi_change(k, currency)}")


def _constraint_line(c: Any) -> str:
    params = [f"{n}={v}" for n, v in (("amount", c.amount), ("currency", c.currency), ("period_months", c.period_months),
                                      ("months", c.months), ("solution", c.solution), ("metric", c.metric),
                                      ("threshold", c.threshold), ("rule", c.rule)) if v not in (None, "")]
    amb = f" [AMBIGUOUS: {c.ambiguity_note}]" if c.is_ambiguous else ""
    return f"- {c.id} {c.kind}: {c.text} ({', '.join(params)}){amb}"


def extraction_brief(ex: RFPExtraction) -> str:
    """Compact, id-annotated rendering of everything intake extracted from the RFP."""
    cl, d = ex.client, ex.deliverable
    cur = cl.currency or "USD"
    slides = f"{d.slide_min if d.slide_min is not None else '?'}-{d.slide_max if d.slide_max is not None else '?'}"
    lines = [
        f"CLIENT: {cl.name} | industry: {cl.industry} | reporting currency: {cur}",
        f"Size facts: {'; '.join(cl.size_facts) or 'none stated'}",
        f"Problem statement: {cl.problem_statement}",
        "",
        "KPIs (client-stated, tier T0):",
        *[_kpi_line(k, cur) for k in ex.kpis],
        "",
        "CONSTRAINTS:",
        *[_constraint_line(c) for c in ex.constraints],
        "",
        "SCOPE AREAS:",
        *[f"- {s.id} {s.name}: {', '.join(s.items)}" for s in ex.scope_areas],
        "",
        "REQUIREMENTS:",
        *[f"- {r.id} [{r.category}{', MUST' if r.must_have else ''}{', ' + r.scope_area_id if r.scope_area_id else ''}] {r.text}"
          for r in ex.requirements],
        "",
        f"DELIVERABLE: {d.format} | slides {slides} | aspect {d.aspect or 'unspecified'}",
        f"  layout rules: {'; '.join(d.layout_rules) or 'none'}",
        f"  required sections: {'; '.join(d.required_sections) or 'none'}",
        f"  other: {'; '.join(d.other) or 'none'}",
        "",
        f"EVALUATION CRITERIA: {'; '.join(ex.evaluation_criteria) or 'none stated'}",
        "OPEN QUESTIONS (left undefined by the RFP):",
        *[f"- {q}" for q in ex.open_questions],
    ]
    if ex.client_changes:  # revision runs only: normal runs render exactly as before
        lines += ["", client_changes_section(ex)]
    return "\n".join(lines)


def client_changes_section(ex: RFPExtraction) -> str:
    """The client's change request as a prompt section ('' for normal runs).

    Without it, later stages see only the patched brief and call the new values (and the 'What changed' slide)
    unexplained or hallucinated."""
    if not ex.client_changes:
        return ""
    return "\n".join([
        "## Client change request (supersedes the original RFP where they conflict)",
        ("The client sent this change after our first proposal. The KPIs, constraints and requirements above already include it; "
         "previous values are listed only so you can explain what changed. It is the client's own instruction (tier T0), "
         "not an assumption, and citing it is not a hallucination."),
        *[f"- {c}" for c in ex.client_changes],
    ])


def _diff_value(field: str, v: Any, kind: str, unit: str, currency: str) -> str:
    """One old/new value from the requirement diff, in the item's own unit where it has one."""
    if v is None or v == "" or v == []:
        return "not stated"
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, (int, float)):
        if kind == "kpi" and field in ("baseline", "target"):
            return fmt_value(float(v), unit, currency)
        if field == "amount":
            return fmt_value(float(v), "currency", currency)
        return f"{v:g}"
    text = "; ".join(map(str, v)) if isinstance(v, list) else str(v)
    return f"'{text[:117] + '...' if len(text) > 120 else text}'"


def revision_diff_lines(diff: dict[str, Any], ex: RFPExtraction) -> list[str]:
    """One plain line per item in a 01_revision_diff (e.g. "K-07 Availability: target 97% -> 92%"), computed in code."""
    cur = ex.client.currency or "USD"
    units = {k.id: (k.unit, k.currency or cur) for k in ex.kpis}
    lines = [f"Added {d['kind'].replace('_', ' ')} {d.get('new_id', '')}: {d['name'][:160]}" for d in diff.get("added", [])]
    lines += [f"Removed {d['kind'].replace('_', ' ')} {d.get('old_id', '')}: {d['name'][:160]}" for d in diff.get("removed", [])]
    for d in diff.get("modified", []):
        unit, c = units.get(d.get("new_id", ""), ("other", cur))
        parts = [f"{f} {_diff_value(f, a, d['kind'], unit, c)} -> {_diff_value(f, b, d['kind'], unit, c)}"
                 for f, (a, b) in d.get("changes", {}).items()]
        label = " ".join(x for x in (d.get("new_id") or d.get("old_id") or "", d["name"][:120]) if x)
        lines.append(f"{label}: {'; '.join(parts)}")
    return lines


CHANGE_REQUEST_CHARS = 1500  # the client's own words, shown in every later prompt; the diff lines carry the detail


def client_change_lines(diff: dict[str, Any], ex: RFPExtraction, change_request: str) -> list[str]:
    """RFPExtraction.client_changes for a revision run: one line per diff item, then the client's own words on one line."""
    words = " ".join(change_request.split())
    if len(words) > CHANGE_REQUEST_CHARS:
        words = words[:CHANGE_REQUEST_CHARS].rsplit(" ", 1)[0] + " ..."
    return [*revision_diff_lines(diff, ex), f"Client's words: {words}"]


def constraint_review_brief(review: ConstraintReview | None) -> str:
    """Conflicts, ambiguities and planned assumptions from the constraint compiler."""
    if review is None:
        return "No constraint review available."
    lines = ["Conflicts:", *[f"- {', '.join(c.constraint_ids)}: {c.description}" for c in review.conflicts]]
    lines += ["Ambiguities:", *[f"- {a}" for a in review.ambiguities]]
    lines += ["Assumptions we will make:", *[f"- {a}" for a in review.assumptions_we_will_make]]
    return "\n".join(lines)


def issue_tree_brief(tree: IssueTree | None) -> str:
    """Governing question, KPI interactions, issue nodes and root causes with ids."""
    if tree is None:
        return "No issue tree available."
    lines = [f"Governing question: {tree.governing_question}", "KPI interactions:", *[f"- {n}" for n in tree.kpi_driver_notes]]
    lines.append("Issues:")
    lines += [f"- {n.id} (parent {n.parent_id or 'root'}; {', '.join(n.kpi_ids)}) {n.question} -> {n.hypothesis}" for n in tree.nodes]
    lines.append("Root causes:")
    lines += [f"- {r.id} ({', '.join(r.kpi_ids)}; {r.status}) {r.hypothesis} | mechanism: {r.mechanism} | test: {r.diagnostic_test}"
              for r in tree.root_causes]
    return "\n".join(lines)


def evidence_brief(evidence: list[EvidenceItem], currency: str) -> str:
    """One line per accepted evidence item, with tier, value/range, context and caveats."""
    if not evidence:
        return "No accepted evidence."
    out = []
    for e in evidence:
        rng = ""
        if e.range_low is not None or e.range_high is not None:
            lo = fmt_value(e.range_low, e.unit, currency) if e.range_low is not None else "?"
            hi = fmt_value(e.range_high, e.unit, currency) if e.range_high is not None else "?"
            rng = f" (range {lo} to {hi})"
        vendor = " VENDOR-REPORTED" if e.vendor_reported else ""
        out.append(f"- {e.id} [{e.tier}{vendor}, support {e.support}] {e.publisher} {e.year or 'n.d.'}: {e.metric} = "
                   f"{fmt_value(e.value, e.unit, currency)}{rng} | {e.segment}, {e.geography} | def: {e.definition}"
                   + (f" | caveats: {e.caveats}" if e.caveats else ""))
    return "\n".join(out)


def value_model_brief(vm: ValueModelDraft | None, currency: str) -> str:
    """Pools, levers (with pool, range, evidence, timing, guardrail) and cost lines."""
    if vm is None:
        return "No value model available."
    lines = ["Pools:"]
    lines += [f"- {p.id} {p.name}: {fmt_value(p.baseline_annual, 'currency', currency)}/yr ({p.kind}; source {p.source}"
              + (f"; margin {p.margin_rate:.0%}" if p.margin_rate is not None else "") + f") {p.note}" for p in vm.pools]
    lines.append("Levers:")
    for lv in vm.levers:
        r = lv.impact_pct_of_pool
        ev = ", ".join(lv.evidence_ids) or "none"
        lines.append(f"- {lv.id} {lv.name} [{lv.scope_area_id}; pool {lv.pool_id}; {lv.pnl_effect}] {r.low:g}/{r.base:g}/{r.high:g}% of pool; "
                     f"start M{lv.start_month}, full by +{lv.months_to_full} mo; evidence {ev}"
                     + ("; ASSUMPTION" if lv.is_assumption else "") + f"; KPIs {', '.join(lv.kpi_ids)}; guardrail: {lv.guardrail_metric}"
                     + f" | {lv.mechanism}")
    lines.append("Costs:")
    lines += [f"- {c.id} {c.item} [{c.category}] Y1 {fmt_value(c.y1, 'currency', currency)}, Y2 {fmt_value(c.y2, 'currency', currency)}, "
              f"Y3 {fmt_value(c.y3, 'currency', currency)} | {c.basis}" + (" (assumption)" if c.is_assumption else "") for c in vm.costs]
    lines += ["Value-model assumptions:", *[f"- {a}" for a in vm.assumptions]]
    return "\n".join(lines)


def _r3(r: Any, unit: str, currency: str) -> str:
    return f"low {fmt_value(r.low, unit, currency)} / base {fmt_value(r.base, unit, currency)} / high {fmt_value(r.high, unit, currency)}"


def business_case_brief(bc: BusinessCase | None) -> str:
    """Headline numbers of the code-built business case, incl. waterfall and pool utilisation."""
    if bc is None:
        return "No business case computed yet."
    cur = bc.currency
    m = lambda v: fmt_value(v, "currency", cur)
    lines = [
        f"Currency {cur} | horizon {bc.horizon_months} months | time-to-value deadline: "
        + (f"month {bc.ttv_months}" if bc.ttv_months else "none stated"),
        f"Annual run-rate benefit at full ramp: {_r3(bc.annual_run_rate_total, 'currency', cur)}",
        f"Cumulative benefit over horizon: {_r3(bc.cumulative_benefit_horizon, 'currency', cur)}",
        f"Benefit realised by time-to-value month: {_r3(bc.benefit_by_ttv_month, 'currency', cur)}",
        f"One-off working-capital release (cash, excluded from ROI): {_r3(bc.one_off_working_capital, 'currency', cur)}",
        f"Total cost {m(bc.costs_total)} (by year: {', '.join(m(c) for c in bc.costs_by_year)}) | budget cap "
        + (m(bc.budget_cap) if bc.budget_cap is not None else "none") + " | headroom "
        + (m(bc.budget_headroom) if bc.budget_headroom is not None else "n/a"),
        f"ROI over horizon: {_r3(bc.roi_horizon, 'ratio', cur)} | payback month (base): {bc.payback_month_base or 'not within horizon'}",
        "Waterfall (levers applied in sequence to the REMAINING pool - no double count):",
        *[f"- {w.lever_id} on {w.pool_id} (remaining before {m(w.pool_remaining_before)}): run-rate {_r3(w.annual_run_rate, 'currency', cur)}"
          for w in bc.waterfall],
        "Pool utilisation: " + "; ".join(bc.pool_utilisation),
    ]
    return "\n".join(lines)


def realism_brief(realism: list[TargetRealism], consistency: list[str] | None = None) -> str:
    """The target-realism table (one row per KPI) plus internal-consistency findings."""
    if not realism:
        return "No realism assessment available."
    lines = [f"- {r.kpi_id} {r.verdict.upper()}: required {r.required_change}; achievable {r.achievable_range}; recommended "
             f"{r.recommended_target} | evidence {', '.join(r.evidence_ids) or 'none'} | {r.rationale}"
             + (f" | data gaps: {'; '.join(r.data_gaps)}" if r.data_gaps else "") for r in realism]
    if consistency:
        lines += ["Consistency findings in the client's numbers:", *[f"- {c}" for c in consistency]]
    return "\n".join(lines)


def claims_brief(claims: list[Claim]) -> str:
    """One line per claim with kind, evidence ids and assumption flag."""
    return "\n".join(f"- {c.id} [{c.kind}{', ASSUMPTION' if c.is_assumption else ''}; {c.confidence}; ev {', '.join(c.evidence_ids) or 'none'}] {c.text}"
                     for c in claims) or "No claims."


def storyline_brief(s: Storyline | None) -> str:
    """SCQA, governing thought and numbered key lines."""
    if s is None:
        return "No storyline available."
    lines = [f"Situation: {s.situation}", f"Complication: {s.complication}", f"Question: {s.question}", f"Answer: {s.answer}",
             f"Governing thought: {s.governing_thought}", "Key lines:"]
    lines += [f"  [{i}] {k.message} (claims {', '.join(k.claim_ids) or 'none'})" for i, k in enumerate(s.key_lines)]
    return "\n".join(lines)


def solution_brief(plan: SolutionPlan | None) -> str:
    """Initiatives per scope area, out-of-scope list, risks and roadmap notes."""
    if plan is None:
        return "No solution plan available."
    lines: list[str] = []
    for a in plan.areas:
        lines.append(f"{a.scope_area_id}: {a.summary}")
        lines += [f"  - {i.id} {i.name} [{i.phase}, M{i.start_month}-M{i.end_month}; reqs {', '.join(i.requirement_ids)}; levers "
                  f"{', '.join(i.lever_ids) or 'none'}] {i.description} | guardrail: {i.no_harm_guardrail}" for i in a.initiatives]
        if a.out_of_scope:
            lines.append(f"  out of scope: {'; '.join(a.out_of_scope)}")
    lines.append("Risks:")
    lines += [f"- {r.id} ({r.likelihood}/{r.impact}) {r.description} -> {r.mitigation} [owner {r.owner}]" for r in plan.risks]
    lines += ["Roadmap notes:", *[f"- {n}" for n in plan.roadmap_notes]]
    return "\n".join(lines)


CLIENT_CHANGE_OBJECTION_ID = "OBJ-CHANGE"  # the synthetic objection a revision run's first pass carries (runner.py)


def revising_message(what: str, feedback: list[Objection]) -> str:
    """Progress line for a stage revising its previous version: for the client's change request or for QA objections."""
    reason = "the client's change request" if any(o.id == CLIENT_CHANGE_OBJECTION_ID for o in feedback) else "QA objections"
    return f"Revising {what} for {reason}"


def objections_brief(objections: list[Objection]) -> str:
    """Objections with status and any response, for revisers, critics and the responder."""
    if not objections:
        return "None."
    return "\n".join(
        f"- {o.id} [round {o.round}, {o.raised_by}, {o.severity}, {o.category}, status {o.status}] target {o.target_id}: {o.finding}"
        f" | required fix: {o.required_fix}" + (f" | response: {o.response}" if o.response else "")
        + (f" (cites {', '.join(o.response_evidence_ids)})" if o.response_evidence_ids else "")
        for o in objections
    )


def _column_lines(col: Column) -> list[str]:
    lines: list[str] = []
    for b in col.bullets:
        nums = "; ".join(f"{n.display}<-{n.source}" for n in b.numbers)
        meta = ", ".join(x for x in (f"claims {', '.join(b.claim_ids)}" if b.claim_ids else "", f"numbers {nums}" if nums else "") if x)
        lines.append(f"    - {b.text}" + (f" [{meta}]" if meta else ""))
    if col.chart is not None:
        c = col.chart
        series = "; ".join(f"{s.name}: " + ", ".join(f"{cat}={v:g}" for cat, v in zip(c.categories, s.values)) for s in c.series)
        lines.append(f"    chart {c.type} '{c.title}' (unit {c.unit}, data_source {c.data_source}): {series}")
    if col.table is not None:
        lines.append("    table: " + " | ".join(col.table.headers))
        lines += ["      " + " | ".join(r) for r in col.table.rows]
    lines += [f"    card [{c.tag}] {c.title}: {c.body}" for c in col.cards]
    return lines


def slide_text(s: SlideSpec) -> str:
    """Readable rendering of one slide: title, both columns (bullets with claims and number sources), callouts, footnote."""
    lines = [f"{s.id} (#{s.order}) [{s.archetype} | {s.section}] {s.action_title}"]
    for side, col in (("LEFT", s.left), ("RIGHT", s.right)):
        lines.append(f"  {side} ({col.kind}): {col.heading}")
        lines += _column_lines(col)
    lines += [f"  CALLOUT {c.kind}: {c.text}" for c in s.callouts]
    lines.append(f"  footnote: {s.footnote}")
    lines.append(f"  refs: requirements {', '.join(s.requirement_ids) or 'none'}; claims {', '.join(s.claim_ids) or 'none'}; "
                 f"evidence {', '.join(s.evidence_ids) or 'none'}")
    return "\n".join(lines)


def deck_brief(deck: DeckSpec | None) -> str:
    """The whole deck as readable text, slide by slide."""
    if deck is None:
        return "No deck."
    return f"DECK: {deck.title} - {deck.subtitle}\n\n" + "\n\n".join(slide_text(s) for s in deck.slides)


def bundle_briefs(bundle: ArtifactBundle) -> dict[str, str]:
    """All research-pack briefs as prompt variables (same keys for every strategy / QA prompt)."""
    cur = bundle.extraction.client.currency or "USD"
    return {
        "extraction": extraction_brief(bundle.extraction),
        "constraint_review": constraint_review_brief(bundle.constraint_review),
        "issue_tree": issue_tree_brief(bundle.issue_tree),
        "evidence": evidence_brief(bundle.evidence, cur),
        "value_model": value_model_brief(bundle.value_model, cur),
        "business_case": business_case_brief(bundle.business_case),
        "realism": realism_brief(bundle.realism, bundle.consistency_findings),
        "claims": claims_brief(bundle.claims),
        "storyline": storyline_brief(bundle.storyline),
        "solution": solution_brief(bundle.solution),
        "data_gaps": "\n".join(f"- {g}" for g in bundle.data_gaps) or "none recorded",
        "assumptions": "\n".join(f"- {a}" for a in bundle.assumptions) or "none recorded",
    }
