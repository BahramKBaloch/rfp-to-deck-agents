"""Loads the answer key of every example RFP under examples/rfps/ (used by tests that must hold for every fixture)."""

from __future__ import annotations

from pathlib import Path

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "rfps"


def answer_keys() -> list[tuple[str, dict]]:
    import yaml

    return [(d.name, yaml.safe_load((d / "answer_key.yaml").read_text())) for d in sorted(EXAMPLES.iterdir()) if (d / "answer_key.yaml").exists()]
