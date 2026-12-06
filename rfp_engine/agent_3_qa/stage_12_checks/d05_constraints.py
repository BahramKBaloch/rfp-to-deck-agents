"""D5 · Constraints — one result per client constraint (``D5:<C-id>``); severity depends on the constraint kind.

Rule: the proposal respects every constraint the client stated (budget cap, time to value, excluded solutions, metrics
that must not get worse, accounting rules). The rules themselves are in ``constraint_rules.py`` in this folder; this
module plugs them into the stage 12 list.
"""

from __future__ import annotations

from .constraint_rules import check_constraints
from .index import Index
from .schema import CheckResult


def check_d5(idx: Index) -> list[CheckResult]:
    """D5: one CheckResult per extracted constraint (``check_id = 'D5:<C-id>'``)."""
    return check_constraints(idx.bundle)
