"""Fixtures for the UI tests: tracing and the password gate off, and the demo runs written once before the first UI test."""

from __future__ import annotations

import make_demo_runs as mock
import pytest


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RFP_TRACING", "0")
    monkeypatch.setenv("APP_PASSWORD", "")


@pytest.fixture(scope="session", autouse=True)
def mock_runs() -> None:
    mock.make_mock_runs()
