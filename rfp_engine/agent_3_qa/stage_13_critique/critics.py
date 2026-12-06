"""The Partner and CEO critic personas (LLM): each scores the deck on a rubric and raises objections.

Critics see what the client would see (the deck, rendered as text with numbers and sources) plus the
research-pack summaries and the deterministic check results - never the authors' reasoning.
"""

from __future__ import annotations

from typing import Literal, get_args

from rfp_engine.agent_3_qa.stage_12_checks.schema import CheckResult
from rfp_engine.agent_3_qa.stage_14_gate.schema import Objection
from rfp_engine.core.briefs import bundle_briefs, deck_brief, objections_brief
from rfp_engine.core.context import ArtifactBundle, RunContext
from rfp_engine.core.llm.structured import structured_checked

from .schema import Critique, RubricScore

DECK_TARGET = "DECK"  # target_id for objections about the deck as a whole
CRITERIA: tuple[str, ...] = get_args(RubricScore.model_fields["criterion"].annotation)


def checks_brief(checks: list[CheckResult]) -> str:
    """Failed deterministic checks first (with detail), then a one-line list of passed check ids."""
    failed = [c for c in checks if not c.passed]
    lines = [f"- FAILED {c.check_id} {c.name} [{c.severity}] targets {', '.join(c.target_ids) or '-'}: {c.detail}" for c in failed]
    passed = [c.check_id for c in checks if c.passed]
    lines.append(f"Passed: {', '.join(passed) or 'none'}")
    return "\n".join(lines) if checks else "No deterministic checks were run."


def validate_critique(c: Critique, known_ids: set[str]) -> list[str]:
    """Each rubric criterion exactly once with a 1-5 score; objection targets resolve; blockers imply no sign-off."""
    errors: list[str] = []
    got = [r.criterion for r in c.rubric]
    errors += [f"rubric is missing criterion '{k}'" for k in CRITERIA if k not in got]
    errors += [f"rubric criterion '{k}' appears {got.count(k)} times" for k in set(got) if got.count(k) > 1]
    errors += [f"rubric '{r.criterion}': score {r.score} outside 1-5" for r in c.rubric if not 1 <= r.score <= 5]
    for o in c.objections:
        if o.target_id != DECK_TARGET and o.target_id not in known_ids:
            errors.append(f"objection target_id '{o.target_id}' is unknown; use a slide/lever/evidence/claim id shown, or '{DECK_TARGET}'")
    if c.would_sign and any(o.severity == "blocker" for o in c.objections):
        errors.append("would_sign is true although you raised a blocker")
    return errors


def _normalise(c: Critique, known_ids: set[str]) -> Critique:
    rubric = [r.model_copy(update={"score": min(5, max(1, r.score))}) for r in c.rubric]
    objections = [o if o.target_id in known_ids else o.model_copy(update={"target_id": DECK_TARGET}) for o in c.objections]
    would_sign = c.would_sign and not any(o.severity == "blocker" for o in objections)
    return c.model_copy(update={"rubric": rubric, "objections": objections, "would_sign": would_sign})


def critique(ctx: RunContext, persona: Literal["partner", "ceo"], bundle: ArtifactBundle, checks: list[CheckResult],
             round: int, prior: list[Objection]) -> Critique:
    """Run one critic persona (roles 'critic_partner' / 'critic_ceo'); the caller persists the result."""
    stage, step = "13_critique", persona
    known = set(bundle.ids())
    ctx.say("qa", stage, f"{persona.upper()} review, round {round}", step=step)
    variables = {**bundle_briefs(bundle), "deck": deck_brief(bundle.deck), "checks": checks_brief(checks), "round": round,
                 "prior": objections_brief(prior), "has_prior": bool(prior), "deck_target": DECK_TARGET}
    out, _ = structured_checked(ctx, "qa", f"critic_{persona}", f"13_critique.{persona}", Critique, stage=stage, step=step, variables=variables,
                                validate=lambda c: validate_critique(c, known))
    out = _normalise(out, known)
    low = min((r.score for r in out.rubric), default=0)
    sev = {s: sum(1 for o in out.objections if o.severity == s) for s in ("blocker", "major", "minor")}
    ctx.say("qa", stage, f"{persona.upper()}: min score {low}, {sev['blocker']} blocker / {sev['major']} major / {sev['minor']} minor; "
            f"{'would sign' if out.would_sign else 'would not sign'}", step=step)
    return out
