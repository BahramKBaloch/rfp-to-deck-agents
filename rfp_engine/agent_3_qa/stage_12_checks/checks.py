"""The 12 deterministic quality checks D1-D12 (code only, no LLM), in the order they run.

Each check lives in its own module (``d01_ids.py`` ... ``d12_overpromise.py``); the shared lookup index and number
binder are in ``index.py``. Each check returns one ``CheckResult`` (D5 returns one per constraint). ``detail`` is a
``"; "``-separated list of ``"<target id>: <finding>"`` items so objections can be routed per target.

Severity: D1, D2, D4, D6, D7 = blocker · D3, D8, D9, D10, D11 = major · D12 = major for hard guarantees,
else minor · D5 per constraint kind (see ``constraint_rules.py``).
"""

from __future__ import annotations

from collections.abc import Callable

from rfp_engine.core.context import ArtifactBundle

from .d01_ids import check_d1
from .d02_quotes import check_d2
from .d03_numbers import check_d3
from .d04_recompute import check_d4
from .d05_constraints import check_d5
from .d06_double_count import check_d6
from .d07_grounding import check_d7
from .d08_coverage import check_d8
from .d09_scope import check_d9
from .d10_format import check_d10
from .d11_sources import check_d11
from .d12_overpromise import check_d12
from .index import Index
from .schema import CheckResult

# (check id, name, severity reported if the check crashes, check function). D5 and D12 set their own severity
# when they run normally.
CHECKS: list[tuple[str, str, str, Callable[[Index], CheckResult | list[CheckResult]]]] = [
    ("D1", "ID resolution", "blocker", check_d1),
    ("D2", "Quote verification", "blocker", check_d2),
    ("D3", "Number binding", "major", check_d3),
    ("D4", "Recompute", "blocker", check_d4),
    ("D5", "Compiled constraints", "blocker", check_d5),
    ("D6", "Double counting", "blocker", check_d6),
    ("D7", "Grounding", "blocker", check_d7),
    ("D8", "Coverage", "major", check_d8),
    ("D9", "Scope", "major", check_d9),
    ("D10", "Format", "major", check_d10),
    ("D11", "Source quality", "major", check_d11),
    ("D12", "Overpromise lexicon", "minor", check_d12),
]


def _crashed(check_id: str, name: str, severity: str, err: Exception) -> CheckResult:
    """A check that raised is reported as a failure (never silently skipped)."""
    return CheckResult(check_id=check_id, name=name, passed=False, severity=severity, target_ids=[],
                       detail=f"check crashed: {type(err).__name__}: {err}")



def run_checks(bundle: ArtifactBundle) -> list[CheckResult]:
    """Run D1-D12 over a bundle. D5 contributes one result per constraint (``D5:<C-id>``)."""
    idx = Index.build(bundle)
    results: list[CheckResult] = []
    for check_id, name, severity, fn in CHECKS:
        try:
            out = fn(idx)
        except Exception as err:  # noqa: BLE001 - surfaced as a failed check, not swallowed
            results.append(_crashed(check_id, name, severity, err))
            continue
        results.extend(out if isinstance(out, list) else [out])
    return results
