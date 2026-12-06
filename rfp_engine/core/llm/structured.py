"""A structured LLM call with one repair round driven by code checks.

``structured_checked`` wraps ``LLMClient.structured``: code validates the parsed output and, if it breaks a
rule, re-asks once with the errors and the previous answer.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

if TYPE_CHECKING:
    from rfp_engine.core.context import RunContext



def structured_checked[T: BaseModel](ctx: RunContext, agent: str, role: str, prompt: str, schema: type[T], *, stage: str,
                       variables: dict[str, Any], validate: Callable[[T], list[str]], max_tokens: int = 16000,
                       call_name: str | None = None, step: str = "") -> tuple[T, list[str]]:
    """Call ``ctx.llm.structured`` and run ``validate`` on the result; on errors re-ask once.

    Every prompt used here must render the ``repair_errors`` / ``previous_output`` block. Returns the
    final output and the errors that remain after the repair round (empty when it validated); the caller
    decides whether remaining errors are fatal.
    """
    base = {**variables, "repair_errors": [], "previous_output": ""}
    out = ctx.llm.structured(role, prompt, schema, stage=stage, step=step, variables=base, max_tokens=max_tokens, call_name=call_name)
    errors = validate(out)
    if not errors:
        return out, []
    ctx.warn(agent, stage, f"{prompt}: {len(errors)} rule violation(s); re-asking once", step=step, errors=errors[:20])
    retry = {**variables, "repair_errors": errors[:40], "previous_output": out.model_dump_json()}
    out = ctx.llm.structured(role, prompt, schema, stage=stage, step=step, variables=retry, max_tokens=max_tokens, call_name=call_name)
    remaining = validate(out)
    if remaining:
        ctx.warn(agent, stage, f"{prompt}: {len(remaining)} violation(s) remain after repair", step=step, errors=remaining[:20])
    return out, remaining
