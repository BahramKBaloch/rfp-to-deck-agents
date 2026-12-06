"""UI launcher: starting runs from the UI, including when the engine is not installed."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from rfp_engine.ui import launcher

# --------------------------------------------------------------------------- launcher


def test_launcher_engine_unavailable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setitem(sys.modules, "rfp_engine.runner", None)
    rfp = tmp_path / "rfp.md"
    rfp.write_text("x")
    with pytest.raises(launcher.EngineUnavailable, match="Engine not available"):
        launcher.start_new_run(rfp, "t", {})
    with pytest.raises(launcher.EngineUnavailable):
        launcher.start_revision("mock-demo", "change budget")


def test_launcher_calls_runner(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[tuple] = []
    fake = type(sys)("rfp_engine.runner")
    fake.start_run = lambda cfg: calls.append(("run", cfg)) or "new-run"
    fake.start_revision = lambda parent, cr: calls.append(("rev", parent, cr)) or "new-rev"
    monkeypatch.setitem(sys.modules, "rfp_engine.runner", fake)
    rfp = tmp_path / "rfp.md"
    rfp.write_text("x")
    assert launcher.start_new_run(rfp, "label", {"profile": "dev", "max_qa_rounds": 2, "evidence_mode": "frozen"}) == "new-run"
    cfg = calls[0][1]
    assert cfg.max_qa_rounds == 2 and cfg.evidence_mode == "frozen" and cfg.run_label == "label"
    assert cfg.models and all("haiku" in m or "luna" in m for m in cfg.models.values())
    assert launcher.start_revision("p", "do x") == "new-rev"


def test_launcher_validates_options(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        launcher.build_run_config(tmp_path / "a.md", "x", {"max_qa_rounds": 5})
    with pytest.raises(ValueError):
        launcher.build_run_config(tmp_path / "a.md", "x", {"evidence_mode": "nope"})
    with pytest.raises(ValueError):
        launcher.save_upload("evil.exe", b"x")
    assert launcher.build_run_config(tmp_path / "a.md", "x", {}).models == {}


# --------------------------------------------------------------------------- review regressions


def test_engine_stub_holds_even_after_real_import(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A disabled engine must stay disabled when ``rfp_engine.runner`` was imported earlier in the process."""
    import rfp_engine

    monkeypatch.setattr(rfp_engine, "runner", object(), raising=False)  # as if imported by another test
    monkeypatch.setitem(sys.modules, "rfp_engine.runner", None)
    rfp = tmp_path / "rfp.md"
    rfp.write_text("x")
    with pytest.raises(launcher.EngineUnavailable):
        launcher.start_new_run(rfp, "t", {})
