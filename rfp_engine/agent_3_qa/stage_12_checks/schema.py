"""Stage 12 schemas: the result of one deterministic check (D1-D12)."""

from __future__ import annotations

from rfp_engine.core.schemas.common import Severity, Strict

# ---- Output (handed to other stages) ----


class CheckResult(Strict):
    check_id: str  # D1..D12
    name: str
    passed: bool
    severity: Severity
    target_ids: list[str]
    detail: str
