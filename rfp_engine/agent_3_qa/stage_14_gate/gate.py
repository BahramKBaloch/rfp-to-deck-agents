"""The quality-gate decision for one QA round: pass, revise or force exit."""

from __future__ import annotations

from rfp_engine.agent_3_qa.stage_12_checks.schema import CheckResult
from rfp_engine.agent_3_qa.stage_13_critique.schema import Critique, RubricScore

from .objections import objections_from_checks
from .schema import GateResult, Objection, Owner

BLOCKING = ("blocker", "major")
OPEN_STATUSES = ("open", "rebuttal_rejected")


def _is_open_blocking(o: Objection) -> bool:
    return o.status in OPEN_STATUSES and o.severity in BLOCKING


def _rubric_min(scores: list[RubricScore]) -> float | None:
    return float(min(s.score for s in scores)) if scores else None


def decide(round: int, checks: list[CheckResult], partner: Critique | None, ceo: Critique | None,
           objections: list[Objection], max_rounds: int, min_rubric: float = 3.5) -> GateResult:
    """Gate decision for one QA round.

    pass  iff every blocker/major check passed, no open blocker/major objection, and the lowest rubric
          score of both critics is >= ``min_rubric`` (skipped, and said so, when no critic ran);
    force_exit if not passing and ``round >= max_rounds``; otherwise revise.
    ``route_to`` = sorted owners of open blocker/major objections plus owners of failing blocking checks
    (so rework is never routed nowhere); a pure rubric failure routes to strategy.
    """
    failing = [c for c in checks if not c.passed and c.severity in BLOCKING]
    open_ = [o for o in objections if _is_open_blocking(o)]
    partner_scores = list(partner.rubric) if partner else []
    ceo_scores = list(ceo.rubric) if ceo else []
    rmin = _rubric_min(partner_scores + ceo_scores)
    rubric_ok = rmin is None or rmin >= min_rubric

    owners: set[Owner] = {o.owner for o in open_}
    owners |= {o.owner for o in objections_from_checks(failing, round)}
    if not rubric_ok and not owners:
        owners.add("strategy")

    reasons: list[str] = []
    if failing:
        reasons.append(f"{len(failing)} blocking checks failed ({', '.join(c.check_id for c in failing)})")
    if open_:
        reasons.append(f"{len(open_)} open blocker/major objections")
    if rmin is None:
        reasons.append("rubric not assessed (no critique)")
    elif not rubric_ok:
        reasons.append(f"min rubric {rmin:.1f} < {min_rubric}")

    passed = not failing and not open_ and rubric_ok
    if passed:
        decision, route = "pass", []
        reason = "All blocking checks passed, no open blocker/major objections" + (
            f", min rubric {rmin:.1f}" if rmin is not None else "; rubric not assessed (no critique)")
    else:
        decision = "force_exit" if round >= max_rounds else "revise"
        route = sorted(owners)
        reason = "; ".join(reasons) + (f"; iteration cap {max_rounds} reached" if decision == "force_exit" else "")

    return GateResult(
        round=round, checks=checks, partner_scores=partner_scores, ceo_scores=ceo_scores,
        rubric_min=rmin if rmin is not None else 0.0,
        open_blockers=sum(1 for o in open_ if o.severity == "blocker"),
        open_majors=sum(1 for o in open_ if o.severity == "major"),
        decision=decision, route_to=route, reason=reason,
    )
