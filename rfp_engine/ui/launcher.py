"""Start engine runs from the UI.

The engine (``rfp_engine.runner``) is imported lazily so the UI can browse and replay recorded runs
on a machine where the engine (or its API key) is not available. When it cannot be imported,
``EngineUnavailable`` is raised with a message the UI shows verbatim.
"""

from __future__ import annotations

import importlib
import re
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import yaml

from rfp_engine.core import runstore
from rfp_engine.core.schemas.run import RunConfig

PROFILES = ("default", "dev")
EVIDENCE_MODES = ("live", "frozen")
UPLOAD_SUFFIXES = (".pdf", ".docx", ".md", ".txt")


class EngineUnavailable(RuntimeError):
    """The engine module could not be imported (not installed in this deployment, or broken)."""


def _runner() -> ModuleType:
    # importlib (not ``from .. import runner``) so that a module disabled in ``sys.modules`` stays disabled
    # even when the package attribute was set by an earlier import.
    try:
        runner = importlib.import_module("rfp_engine.runner")
    except ImportError as e:
        raise EngineUnavailable(
            f"Engine not available: could not import rfp_engine.runner ({e}). "
            "You can still browse and replay recorded runs."
        ) from e
    return runner


def profile_models(profile: str) -> dict[str, str]:
    """Role -> model overrides for a named profile in ``config.yaml`` (empty for ``default``)."""
    if profile == "default":
        return {}
    cfg = yaml.safe_load((runstore.ROOT / "config.yaml").read_text())
    profiles = cfg.get("profiles", {})
    if profile not in profiles:
        raise ValueError(f"unknown profile '{profile}' (config.yaml defines: {', '.join(profiles) or 'none'})")
    return {**cfg.get("models", {}), **profiles[profile].get("models", {})}


def _config_limits() -> dict[str, Any]:
    """Run limits from config.yaml (cost cap, research breadth) - the UI does not expose these."""
    lim = (yaml.safe_load((runstore.ROOT / "config.yaml").read_text()) or {}).get("limits", {})
    keys = {"max_cost_usd_per_run": "max_cost_usd", "max_research_questions": "max_research_questions",
            "max_sources_per_question": "max_sources_per_question"}
    return {field: lim[k] for k, field in keys.items() if k in lim}


def build_run_config(rfp_file_path: Path, label: str, options: dict[str, Any]) -> RunConfig:
    """Translate UI options (``profile``, ``max_qa_rounds``, ``evidence_mode``) into a ``RunConfig``."""
    profile = options.get("profile", "default")
    rounds = int(options.get("max_qa_rounds", 3))
    mode = options.get("evidence_mode", "live")
    if not 1 <= rounds <= 3:
        raise ValueError(f"max_qa_rounds must be 1-3, got {rounds}")
    if mode not in EVIDENCE_MODES:
        raise ValueError(f"evidence_mode must be one of {EVIDENCE_MODES}, got {mode!r}")
    return RunConfig(
        rfp_path=str(rfp_file_path),
        run_label=label,
        models=profile_models(profile),
        max_qa_rounds=rounds,
        evidence_mode=mode,
        **_config_limits(),
    )


def start_new_run(rfp_file_path: Path, label: str, options: dict[str, Any]) -> str:
    """Start a run in the engine's background thread and return its run id immediately.

    Raises ``EngineUnavailable`` if the engine cannot be imported, ``FileNotFoundError`` if the RFP is missing.
    """
    if not rfp_file_path.is_file():
        raise FileNotFoundError(f"RFP file not found: {rfp_file_path}")
    config = build_run_config(rfp_file_path, label, options)
    return _runner().start_run(config)


def start_revision(parent_run_id: str, change_request: str) -> str:
    """Start a revision of ``parent_run_id`` driven by a free-text change request; returns the new run id."""
    if not change_request.strip():
        raise ValueError("change request is empty")
    return _runner().start_revision(parent_run_id, change_request)


def save_upload(filename: str, content: bytes) -> Path:
    """Persist an uploaded RFP under ``<runs>/_uploads/`` (shared volume in the cloud) and return its path."""
    suffix = Path(filename).suffix.lower()
    if suffix not in UPLOAD_SUFFIXES:
        raise ValueError(f"unsupported file type '{suffix}' (allowed: {', '.join(UPLOAD_SUFFIXES)})")
    stem = re.sub(r"[^A-Za-z0-9_-]+", "-", Path(filename).stem).strip("-")[:60] or "rfp"
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    dest = runstore.RUNS_DIR / "_uploads" / f"{stamp}-{stem}{suffix}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(content)
    return dest
