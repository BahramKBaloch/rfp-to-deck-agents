"""LLM client setup: secrets read from the environment are tolerant of stray whitespace."""

from __future__ import annotations

from pathlib import Path

import pytest

from rfp_engine.core.llm import client as client_mod


def test_api_key_with_trailing_newline_is_stripped(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A key pasted into a secret store with a trailing newline must not reach the Authorization header
    (httpx rejects it, and the SDK reports a misleading 'Connection error' on every call)."""
    monkeypatch.setattr(client_mod, "CACHE_DIR", tmp_path)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-abc123\n")
    llm = client_mod.LLMClient(store=None, tracer=None, max_cost_usd=1.0, models={})
    assert llm.client.api_key == "sk-or-v1-abc123"


def test_missing_or_blank_api_key_raises(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(client_mod, "CACHE_DIR", tmp_path)
    monkeypatch.setenv("OPENROUTER_API_KEY", "  \n")
    with pytest.raises(client_mod.LLMError):
        client_mod.LLMClient(store=None, tracer=None, max_cost_usd=1.0, models={})
