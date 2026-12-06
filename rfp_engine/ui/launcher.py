"""Start engine runs from the UI.

The engine (``rfp_engine.runner``) is imported lazily so the UI can browse and replay recorded runs
on a machine where the engine (or its API key) is not available. When it cannot be imported,
``EngineUnavailable`` is raised with a message the UI shows verbatim.
"""

from __future__ import annotations

import importlib
import os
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
MAX_QA_ROUNDS_UI = 6  # UI cap on QA rounds. Worst case 5 + 10*rounds graph steps = 65, under runner's recursion_limit 80
MIN_BUDGET_USD = 1.0

# Model role -> the agent (registry.AGENTS key) whose stages call it, and those stages. From the ctx.llm.* /
# structured_checked call sites; no role is called by stages of more than one agent.
ROLE_AGENTS: dict[str, tuple[str, str]] = {
    "intake": ("research", "01 Intake, 02 Constraints"),
    "research": ("research", "03 Issue tree, 04 Evidence (screening), 05 Value model, 06 Realism"),
    "search": ("research", "04 Evidence"),
    "extract": ("research", "04 Evidence"),
    "judge": ("research", "04 Evidence"),
    "strategy": ("strategy", "07 Storyline, 08 Solution, 09 Ghost deck"),
    "slides": ("strategy", "10 Slides"),
    "critic_partner": ("qa", "13 Critique"),
    "critic_ceo": ("qa", "13 Critique"),
    "responder": ("qa", "15 Respond"),
}
AUTHOR_ROLES = ("strategy", "slides")
CRITIC_ROLES = ("critic_partner", "critic_ceo")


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


def _config() -> dict[str, Any]:
    return yaml.safe_load((runstore.ROOT / "config.yaml").read_text()) or {}


def profile_models(profile: str) -> dict[str, str]:
    """Role -> model overrides for a named profile in ``config.yaml`` (empty for ``default``)."""
    if profile == "default":
        return {}
    cfg = _config()
    profiles = cfg.get("profiles", {})
    if profile not in profiles:
        raise ValueError(f"unknown profile '{profile}' (config.yaml defines: {', '.join(profiles) or 'none'})")
    return {**cfg.get("models", {}), **profiles[profile].get("models", {})}


def resolved_models(profile: str) -> dict[str, str]:
    """The full role -> model map a profile runs with (``default`` = config.yaml ``models``).

    Same merge as ``runner.resolve_models`` (a test keeps them equal); read here so the UI works without the engine.
    ``default`` honours the ``RFP_PROFILE`` env var like the engine's ``load_config``: an untouched run uses it.
    """
    if profile != "default":
        return profile_models(profile)
    cfg = _config()
    return {**cfg.get("models", {}), **((cfg.get("profiles") or {}).get(env_profile() or "") or {}).get("models", {})}


def env_profile() -> str | None:
    """The ``RFP_PROFILE`` env var when it names a config.yaml profile (the engine then applies it to ``default``)."""
    name = os.environ.get("RFP_PROFILE")
    return name if name and name in (_config().get("profiles") or {}) else None


def model_choices() -> list[str]:
    """Every model id named in config.yaml (``models`` and every profile), sorted."""
    cfg = _config()
    ids = set(cfg.get("models", {}).values())
    for prof in (cfg.get("profiles") or {}).values():
        ids |= set((prof or {}).get("models", {}).values())
    return sorted(ids)


def model_family(model: str) -> str:
    """Provider prefix of an OpenRouter id: ``openai/gpt-6.2-sol`` -> ``openai``."""
    return model.split("/", 1)[0]


def model_id_error(model: str) -> str | None:
    """Why ``model`` is not a usable OpenRouter id (``None`` when it looks fine)."""
    if not model.strip():
        return "is empty"
    if " " in model.strip() or "/" not in model:
        return f"'{model}' is not an OpenRouter id like provider/model (no spaces)"
    return None


def same_family_critics(models: dict[str, str]) -> list[str]:
    """Critic roles whose model family is also used by an authoring role (strategy / slides)."""
    authors = {model_family(models[r]) for r in AUTHOR_ROLES if r in models}
    return [r for r in CRITIC_ROLES if r in models and model_family(models[r]) in authors]


def default_limits() -> dict[str, Any]:
    """Defaults for the run options the UI exposes: config.yaml ``limits.max_qa_rounds`` and ``max_cost_usd_per_run``."""
    lim = _config().get("limits", {})
    return {"max_qa_rounds": int(lim.get("max_qa_rounds", 3)), "max_cost_usd": float(lim.get("max_cost_usd_per_run", 15.0))}


def _config_limits() -> dict[str, Any]:
    """Run limits from config.yaml that the UI does not expose (research breadth)."""
    lim = _config().get("limits", {})
    keys = {"max_research_questions": "max_research_questions", "max_sources_per_question": "max_sources_per_question"}
    return {field: lim[k] for k, field in keys.items() if k in lim}


def _check_limits(options: dict[str, Any]) -> dict[str, Any]:
    """Validated ``max_qa_rounds`` / ``max_cost_usd`` from ``options`` (only the keys present)."""
    out: dict[str, Any] = {}
    if "max_qa_rounds" in options:
        rounds = int(options["max_qa_rounds"])
        if not 1 <= rounds <= MAX_QA_ROUNDS_UI:
            raise ValueError(f"max_qa_rounds must be 1-{MAX_QA_ROUNDS_UI}, got {rounds}")
        out["max_qa_rounds"] = rounds
    if "max_cost_usd" in options:
        cost = float(options["max_cost_usd"])
        if not cost >= MIN_BUDGET_USD:
            raise ValueError(f"budget cap must be at least ${MIN_BUDGET_USD:g}, got {cost:g}")
        out["max_cost_usd"] = cost
    return out


def run_models(profile: str, overrides: dict[str, str] | None = None) -> dict[str, str]:
    """``RunConfig.models`` for a profile plus per-role picks.

    Picks equal to the profile's model are ignored, so with no real change this is exactly what the profile alone
    gives (``{}`` for ``default``, which the engine fills from config.yaml) and the LLM cache keeps hitting.
    """
    base = resolved_models(profile)
    changed = {}
    for role, model in (overrides or {}).items():
        if role not in ROLE_AGENTS:
            raise ValueError(f"unknown model role '{role}'")
        if err := model_id_error(model):
            raise ValueError(f"model for {role} {err}")
        if model.strip() != base.get(role):
            changed[role] = model.strip()
    return {**base, **changed} if changed else profile_models(profile)


def build_run_config(rfp_file_path: Path, label: str, options: dict[str, Any]) -> RunConfig:
    """Translate UI options into a ``RunConfig``.

    Options: ``profile``, ``models`` (role -> model picks), ``max_qa_rounds`` (1-6), ``max_cost_usd`` (>= 1),
    ``evidence_mode``. Missing rounds / budget default to config.yaml ``limits``.
    """
    profile = options.get("profile", "default")
    mode = options.get("evidence_mode", "live")
    limits = {**default_limits(), **_check_limits(options)}
    if mode not in EVIDENCE_MODES:
        raise ValueError(f"evidence_mode must be one of {EVIDENCE_MODES}, got {mode!r}")
    return RunConfig(
        rfp_path=str(rfp_file_path),
        run_label=label,
        models=run_models(profile, options.get("models")),
        evidence_mode=mode,
        **limits,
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


def start_revision(parent_run_id: str, change_request: str, options: dict[str, Any] | None = None) -> str:
    """Start a revision of ``parent_run_id`` driven by a free-text change request; returns the new run id.

    ``options`` may set ``max_qa_rounds`` (1-6) and ``max_cost_usd`` (>= 1); anything not set comes from the parent.
    """
    if not change_request.strip():
        raise ValueError("change request is empty")
    return _runner().start_revision(parent_run_id, change_request, _check_limits(options or {}) or None)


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
