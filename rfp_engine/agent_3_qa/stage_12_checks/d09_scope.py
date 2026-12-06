"""D9 · Scope — severity: major.

Rule: every initiative and lever maps to at least one RFP requirement and to a scope area that exists in the RFP.
"""

from __future__ import annotations

from .index import Index, make_result
from .schema import CheckResult


def check_d9(idx: Index) -> CheckResult:
    """D9: initiatives and levers map to requirements and to scope areas that exist."""
    b = idx.bundle
    scope_ids = {s.id for s in b.extraction.scope_areas}
    requirement_ids = {r.id for r in b.extraction.requirements}

    def scope_ok(sid: str) -> bool:
        return sid in scope_ids or (not scope_ids and sid == "")

    findings: list[tuple[str, str]] = []
    for a in b.solution.areas if b.solution else []:
        if not scope_ok(a.scope_area_id):
            findings.append((a.scope_area_id or "solution", f"solution area scope {a.scope_area_id!r} is not an RFP scope area"))
        for i in a.initiatives:
            if not set(i.requirement_ids) & requirement_ids:
                findings.append((i.id, "initiative maps to no RFP requirement"))
            if not scope_ok(i.scope_area_id):
                findings.append((i.id, f"scope area {i.scope_area_id!r} does not exist"))
    for lv in b.value_model.levers if b.value_model else []:
        if not set(lv.requirement_ids) & requirement_ids:
            findings.append((lv.id, "lever maps to no RFP requirement"))
        if not scope_ok(lv.scope_area_id):
            findings.append((lv.id, f"scope area {lv.scope_area_id!r} does not exist"))
    if b.solution is None:
        findings.append(("solution", "no solution plan"))
    return make_result("D9", "Scope", "major", findings, "Every initiative and lever maps to a requirement and an RFP scope area "
                                                     "(excluded solutions checked in D5)")
