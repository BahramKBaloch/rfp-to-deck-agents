"""Shared test set-up: makes the helper modules in tests/fixtures/, the repo root (for `evals`) and scripts/ importable."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for path in (ROOT / "tests" / "fixtures", ROOT, ROOT / "scripts"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
