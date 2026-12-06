"""D6 · Double counting — severity: blocker.

Rule: each lever sits in one value pool, pool totals stay within their baselines, no pool or lever appears twice, and
working capital is kept out of ROI. The rules are shared with the accounting-rule constraints (D5) and live in
``constraint_rules.py`` in this folder (``double_counting_issues``).
"""

from __future__ import annotations

from .constraint_rules import double_counting_issues
from .index import Index, make_result
from .schema import CheckResult


def check_d6(idx: Index) -> CheckResult:
    """D6: pool sums <= baselines, one pool per lever, no duplicate pools/levers, working capital out of ROI."""
    if idx.bundle.value_model is None:
        return make_result("D6", "Double counting", "blocker", [("value_model", "no value model")], "")
    return make_result("D6", "Double counting", "blocker", double_counting_issues(idx.bundle),
                   "Each lever in one pool, pools within baselines, no duplicates, working capital excluded from ROI")
