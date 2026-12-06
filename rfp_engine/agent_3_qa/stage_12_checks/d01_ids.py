"""D1 · ID resolution — severity: blocker.

Rule: every id the artifacts refer to, every slide number's source and every chart's data source points at something that exists.
"""

from __future__ import annotations

import re

from .index import CLIENT_KINDS, Index, make_result, slide_claim_ids, slide_refs
from .schema import CheckResult


def _ref_list(idx: Index) -> list[tuple[str, str, set[str]]]:
    """(owner id, referenced id, acceptable kinds) for every structural reference in the bundle."""
    b = idx.bundle
    refs: list[tuple[str, str, set[str]]] = []
    refs += [(c.id, e, {"evidence", *CLIENT_KINDS}) for c in b.claims for e in c.evidence_ids]
    if b.value_model:
        for lv in b.value_model.levers:
            refs += [(lv.id, e, {"evidence"}) for e in lv.evidence_ids]
            refs += [(lv.id, r, {"requirement"}) for r in lv.requirement_ids]
            refs += [(lv.id, k, {"kpi"}) for k in lv.kpi_ids]
            if b.issue_tree is not None:
                refs += [(lv.id, rc, {"root_cause"}) for rc in lv.root_cause_ids]
            if lv.pool_id or lv.pnl_effect != "non_financial":
                refs.append((lv.id, lv.pool_id, {"pool"}))
        for p in b.value_model.pools:
            if re.fullmatch(r"(EV|K|C)-[\w.-]+", p.source.strip()):
                refs.append((p.id, p.source.strip(), {"evidence", "kpi", "constraint"}))
        refs += [(c.id, e, {"evidence"}) for c in b.value_model.costs for e in c.evidence_ids]
    for r in b.realism:
        refs.append((f"realism:{r.kpi_id}", r.kpi_id, {"kpi"}))
        refs += [(f"realism:{r.kpi_id}", e, {"evidence", *CLIENT_KINDS}) for e in r.evidence_ids]
    if b.storyline:
        refs += [("storyline", c, {"claim"}) for kl in b.storyline.key_lines for c in kl.claim_ids]
    if b.issue_tree:
        refs += [(n.id, k, {"kpi"}) for n in b.issue_tree.nodes for k in n.kpi_ids]
        refs += [(rc.id, k, {"kpi"}) for rc in b.issue_tree.root_causes for k in rc.kpi_ids]
    if b.solution:
        for area in b.solution.areas:
            for ini in area.initiatives:
                refs += [(ini.id, r, {"requirement"}) for r in ini.requirement_ids]
                refs += [(ini.id, lv, {"lever"}) for lv in ini.lever_ids]
    for s in idx.slides:
        refs += [(s.id, e, {"evidence"}) for e in s.evidence_ids]
        refs += [(s.id, c, {"claim"}) for c in slide_claim_ids(s)]
        refs += [(s.id, r, {"requirement", "kpi", "constraint"}) for r in s.requirement_ids]
    return refs


def _source_resolves(source: str, idx: Index) -> bool:
    src = source.strip()
    if src.startswith("CALC:"):
        return src in idx.catalog
    if src.upper().startswith("ASSUMPTION:"):
        return bool(src.split(":", 1)[1].strip())
    return idx.ids.get(src) in {"evidence", "kpi", "constraint"}


def _chart_source_resolves(source: str, idx: Index) -> bool:
    """A chart may cite one source or the common prefix of several CALC paths (e.g. ``CALC:waterfall``)."""
    src = source.strip()
    if src.startswith("CALC:") and len(src) > len("CALC:"):
        return any(path.startswith(src) for path in idx.catalog)
    return _source_resolves(src, idx)


def check_d1(idx: Index) -> CheckResult:
    """D1: every referenced id (and every NumberRef / chart source) resolves."""
    findings = [(owner, f"-> {ref!r} does not resolve to a {'/'.join(sorted(kinds))}")
                for owner, ref, kinds in _ref_list(idx) if idx.ids.get(ref) not in kinds]
    for s in idx.slides:
        findings += [(s.id, f"number '{r.display}' cites unresolvable source {r.source!r}")
                     for r in slide_refs(s) if not _source_resolves(r.source, idx)]
        for col in (s.left, s.right):
            if col.chart is not None and not _chart_source_resolves(col.chart.data_source, idx):
                findings.append((s.id, f"chart '{col.chart.title}' data_source {col.chart.data_source!r} does not resolve"))
    return make_result("D1", "ID resolution", "blocker", findings, "All referenced ids, NumberRef sources and CALC paths resolve")
