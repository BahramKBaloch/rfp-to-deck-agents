"""Stage 15 schemas: the authors' answer to each objection (fixed or rebutted)."""

from __future__ import annotations

from typing import Literal

from rfp_engine.core.schemas.common import Strict

# ---- Output (handed to other stages) ----
# ResponseBatch is both the LLM reply and the persisted result.


class ObjectionResponse(Strict):
    objection_id: str
    action: Literal["fixed", "rebutted"]
    explanation: str
    evidence_ids: list[str]


class ResponseBatch(Strict):
    responses: list[ObjectionResponse]
