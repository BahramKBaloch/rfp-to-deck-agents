"""Stage 07 schemas: the storyline (situation, complication, question, answer and key lines)."""

from __future__ import annotations

from rfp_engine.core.schemas.common import Strict

# ---- Output (handed to other stages) ----
# Storyline is both the LLM reply and the persisted artifact.


class KeyLine(Strict):
    message: str
    claim_ids: list[str]


class Storyline(Strict):
    situation: str
    complication: str
    question: str
    answer: str
    governing_thought: str  # the one sentence the CEO should remember
    key_lines: list[KeyLine]  # 3-5 supporting arguments (pyramid)
