"""Stage 13 · Critique — Agent 3 · Engagement Lead & QA

What it does: Two critic personas (Partner and CEO), on a different model family from the authors, review the finished
deck and score it against a rubric, raising objections with the fix they require.
Why:     The brief's critique loop: a different AI family reviews as Partner (rigour) and as the client CEO (would I
         sign?), returning scores and typed objections - avoids a model grading its own work.
Reads:   10_deck_spec, 12_checks_round_N, 14_objections, all artifacts; the critics see the deck, this round's check
         results, the objections raised so far and a text brief of every earlier artifact
Writes:  13_critique_partner_round_N, 13_critique_ceo_round_N
Kind:    llm — two personas in parallel; code validates (one repair round), clamps scores and re-targets unknown ids
Prompt:  prompt_partner.md, prompt_ceo.md
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

from pydantic import TypeAdapter

from rfp_engine.agent_3_qa.stage_13_critique.schema import Critique
from rfp_engine.core.stage import Stage

if TYPE_CHECKING:
    from rfp_engine.runner import GraphState, Run


STAGE = Stage(
    id="13_critique", number=13, agent="qa", title="Critique", kind="llm",
    reads=("10_deck_spec", "12_checks_round_N", "14_objections", "*"),
    writes=("13_critique_partner_round_N", "13_critique_ceo_round_N"),
    prompts=("13_critique.partner", "13_critique.ceo"),
    cacheable=False,
)


def run(run: Run, state: GraphState) -> None:
    """Run the Partner and CEO critics in parallel on this round's deck and check results."""
    from rfp_engine.agent_3_qa.stage_13_critique.critics import critique

    rnd = state.get("round", 0)
    checks = TypeAdapter(list).validate_python(run.ctx.store.read_artifact(f"12_checks_round_{rnd + 1}") or [])
    from rfp_engine.agent_3_qa.stage_12_checks.schema import CheckResult

    checks = [CheckResult.model_validate(c) for c in checks]
    parent_span = run.ctx.tracer.current_span_id()

    def one(persona: str) -> Critique:
        run.ctx.tracer.bind_parent(parent_span)
        return critique(run.ctx, persona, run.bundle, checks, rnd, run.ledger)

    with ThreadPoolExecutor(max_workers=2) as pool:
        partner_f, ceo_f = pool.submit(one, "partner"), pool.submit(one, "ceo")
        partner, ceo = partner_f.result(), ceo_f.result()
    run.ctx.store.write_artifact(f"13_critique_partner_round_{rnd + 1}", partner)
    run.ctx.store.write_artifact(f"13_critique_ceo_round_{rnd + 1}", ceo)
    for persona, c in (("Partner", partner), ("CEO", ceo)):
        run.ctx.say("qa", STAGE.id, f"{persona}: {c.persona_summary[:400]}", would_sign=c.would_sign,
                    rubric={r.criterion: r.score for r in c.rubric})
