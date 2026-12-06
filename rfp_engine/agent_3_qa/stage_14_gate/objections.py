"""Turn failed deterministic checks and critic output into typed, routed ``Objection`` records."""

from __future__ import annotations

from typing import get_args

from rfp_engine.agent_3_qa.stage_12_checks.schema import CheckResult
from rfp_engine.agent_3_qa.stage_13_critique.schema import Critique
from rfp_engine.core.schemas.common import ObjectionCategory

from .schema import ROUTING, Objection

MAX_OBJECTIONS_PER_CHECK = 5

# Check id -> objection category (owner follows from ROUTING in schema.py).
CHECK_CATEGORY: dict[str, ObjectionCategory] = {
    "D1": "hallucination",
    "D2": "evidence",
    "D3": "hallucination",
    "D4": "constraint",
    "D5": "constraint",
    "D6": "double_count",
    "D7": "evidence",
    "D8": "scope",
    "D9": "scope",
    "D10": "format",
    "D11": "evidence",
    "D12": "overpromise",
}
# Route by the kind of target that must change: slides / initiatives are fixed by Strategy, levers / pools /
# costs by the value-model stage. Keys are (check id, target kind); kinds come from the id prefix convention.
TARGET_CATEGORY: dict[tuple[str, str], ObjectionCategory] = {
    ("D1", "strategy"): "logic",
    ("D3", "strategy"): "logic",
    ("D4", "strategy"): "logic",
    ("D5", "strategy"): "scope",
    ("D7", "strategy"): "clarity",
    ("D11", "strategy"): "clarity",
    ("D9", "value"): "constraint",
}
_TARGET_PREFIXES: dict[str, tuple[str, ...]] = {"strategy": ("SL", "IN-", "RK-"), "value": ("LV-", "POOL", "COST")}

REQUIRED_FIX: dict[str, str] = {
    "D1": "Remove or correct references to ids that do not exist; cite only accepted evidence, real requirements and catalogued CALC paths.",
    "D2": "Replace quotes with verbatim text from the RFP / source snapshot, or drop the item.",
    "D3": "Bind every number on the slide to a NumberRef (evidence id, KPI/constraint id or CALC path) or remove it.",
    "D4": "Use the value engine's numbers: regenerate the business case and make CALC NumberRefs equal their computed values.",
    "D5": "Change the plan so it satisfies the client's constraint (costs, timing, excluded solutions, guardrails, accounting).",
    "D6": "Remove the double count: one pool per lever, no duplicate pools/levers, keep working capital out of P&L and ROI.",
    "D7": "Cite accepted evidence for each claim or mark it as an assumption, and flag assumptions with an 'assumption' callout.",
    "D8": "Address every must-have requirement and every KPI (with a realism verdict) on at least one slide.",
    "D9": "Map every initiative and lever to an RFP requirement and an existing scope area.",
    "D10": "Respect the deliverable format: slide count, two filled columns, title and text budgets.",
    "D11": "Back benchmarks with T1/T2 or two independent sources; label vendor-reported figures with a callout.",
    "D12": "Replace certainty language with ranges and conditions (e.g. 'expected', 'base case').",
}


def _base_id(check_id: str) -> str:
    return check_id.split(":", 1)[0]


def _category(check_id: str, target_id: str) -> ObjectionCategory:
    base = _base_id(check_id)
    target = target_id.upper()
    for kind, prefixes in _TARGET_PREFIXES.items():
        if target.startswith(prefixes) and (base, kind) in TARGET_CATEGORY:
            return TARGET_CATEGORY[(base, kind)]
    return CHECK_CATEGORY.get(base, "logic")


def _finding_for(check: CheckResult, target_id: str) -> str:
    """The detail items about ``target_id`` (falls back to the whole detail)."""
    targets = target_id.split(",")
    items = [i for i in check.detail.split("; ") if any(i.startswith(f"{t}:") or f" {t} " in f" {i} " for t in targets)]
    return f"{check.name}: " + ("; ".join(items) if items else check.detail)


def _constraint_targets(check: CheckResult, targets: list[str]) -> list[str]:
    """D5 targets are ``[C-id, *affected ids]``. If every affected id routes to the constraint's own owner, one
    objection on the constraint is enough (a budget breach is one problem, not one per cost line); otherwise the
    affected ids are the targets, so e.g. an excluded solution in an initiative goes to Strategy only."""
    own = check.check_id.split(":", 1)[1] if ":" in check.check_id else ""
    others = [t for t in targets if t != own]
    if not own or own not in targets or not others:
        return targets
    own_owner = ROUTING[_category(check.check_id, own)]
    return [own] if all(ROUTING[_category(check.check_id, t)] == own_owner for t in others) else others


def _target_groups(check: CheckResult) -> list[str]:
    """One target per objection; overflow beyond the cap is folded into a single comma-joined target."""
    targets = _constraint_targets(check, check.target_ids or [check.check_id])
    head, rest = targets[:MAX_OBJECTIONS_PER_CHECK], targets[MAX_OBJECTIONS_PER_CHECK:]
    return head + ([",".join(rest)] if rest else [])


def _objection_id(round: int, index: int) -> str:
    return f"OBJ-{round:02d}-{index:02d}"


def objections_from_checks(checks: list[CheckResult], round: int) -> list[Objection]:
    """One open objection per failed check and target (raised_by='deterministic'), ids from OBJ-<round>-01."""
    out: list[Objection] = []
    for check in checks:
        if check.passed:
            continue
        for target in _target_groups(check):
            category = _category(check.check_id, target)
            out.append(Objection(
                id=_objection_id(round, len(out) + 1), round=round, raised_by="deterministic", target_id=target,
                category=category, severity=check.severity, finding=_finding_for(check, target),
                check_used=f"{check.check_id} {check.name} (deterministic)",
                required_fix=REQUIRED_FIX.get(_base_id(check.check_id), "Fix the failing check."),
                owner=ROUTING[category], status="open", response="", response_evidence_ids=[],
            ))
    return out


def objections_from_critique(c: Critique, persona: str, round: int, start_index: int) -> list[Objection]:
    """Critic objections as open, routed Objections; ids continue after ``start_index`` existing ones."""
    if persona not in ("partner", "ceo"):
        raise ValueError(f"persona must be 'partner' or 'ceo', got {persona!r}")
    valid = set(get_args(ObjectionCategory))
    out: list[Objection] = []
    for i, d in enumerate(c.objections, start=1):
        if d.category not in valid:
            raise ValueError(f"unknown objection category {d.category!r}")
        out.append(Objection(
            id=_objection_id(round, start_index + i), round=round, raised_by=persona, target_id=d.target_id,
            category=d.category, severity=d.severity, finding=d.finding, check_used=d.check_used,
            required_fix=d.required_fix, owner=ROUTING[d.category], status="open", response="", response_evidence_ids=[],
        ))
    return out
