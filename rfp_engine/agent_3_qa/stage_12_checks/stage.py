"""Stage 12 · Checks — Agent 3 · Engagement Lead & QA

What it does: Runs the deterministic quality checks D1-D12 on everything produced so far (ids resolve, quotes match,
numbers are bound to sources, constraints respected, no double counting, ...).
Why:     The hard quality gate and guardrails: 12 code checks (ids, quotes, number binding, recompute, constraints,
         double counting, grounding, coverage, scope, format, source quality, overpromising) that an LLM cannot talk its
         way past.
Reads:   all artifacts
Writes:  12_checks_round_N
Kind:    code — no LLM
Prompt:  none
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rfp_engine.core.stage import Stage

if TYPE_CHECKING:
    from rfp_engine.runner import GraphState, Run


STAGE = Stage(
    id="12_checks", number=12, agent="qa", title="Checks", kind="code",
    reads=("*",),
    writes=("12_checks_round_N",),
    cacheable=False,
)


def run(run: Run, state: GraphState) -> None:
    """Run the deterministic checks D1-D12 for this QA round and report the failures."""
    from rfp_engine.agent_3_qa.stage_12_checks.checks import run_checks

    rnd = state.get("round", 0)
    checks = run_checks(run.bundle)
    run.ctx.store.write_artifact(f"12_checks_round_{rnd + 1}", checks)
    failed = [c for c in checks if not c.passed]
    for c in failed:
        run.ctx.store.emit("check_result", "qa", STAGE.id, f"{c.check_id} {c.name}: {c.detail[:200]}", passed=False, severity=c.severity, check_id=c.check_id)
    run.ctx.say("qa", STAGE.id, f"Deterministic checks: {len(checks) - len(failed)}/{len(checks)} passed")
    run.ctx.tracer.score(f"checks_passed_round_{rnd + 1}", float(len(checks) - len(failed)))
