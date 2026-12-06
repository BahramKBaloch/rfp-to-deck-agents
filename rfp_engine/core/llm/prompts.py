"""Prompt files: each stage keeps its prompts next to its code and they are rendered with Jinja2.

Where prompts live and what they are called:
    rfp_engine/agent_*/stage_NN_name/prompt.md          -> prompt id "NN_name"           (e.g. "05_value_model")
    rfp_engine/agent_*/stage_NN_name/prompt_<suffix>.md -> prompt id "NN_name.<suffix>"  (e.g. "04_evidence.search")

File format:
    ---system---
    ...system prompt...
    ---user---
    ...user prompt with {{ variables }}...

The prompt hash (sha256 of the raw file, 12 chars) is recorded with every LLM call so a run's manifest
pins exactly which prompt versions produced it.
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from jinja2 import Environment, StrictUndefined
from pydantic import BaseModel

PACKAGE_DIR = Path(__file__).resolve().parents[2]  # the rfp_engine/ package folder
_env = Environment(undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True, autoescape=False)


def _tojson(x: Any) -> str:
    if isinstance(x, BaseModel):
        return x.model_dump_json(indent=1)
    if isinstance(x, list) and x and isinstance(x[0], BaseModel):
        return json.dumps([i.model_dump(mode="json") for i in x], indent=1)
    return json.dumps(x, indent=1, default=str)


_env.filters["tojson"] = _tojson


def prompt_id(path: Path) -> str:
    """Prompt id for a prompt file: stage_05_value_model/prompt.md -> "05_value_model", prompt_search.md -> "<stage>.search"."""
    stage = path.parent.name.removeprefix("stage_")
    suffix = path.stem.removeprefix("prompt").removeprefix("_")
    return f"{stage}.{suffix}" if suffix else stage


@lru_cache(maxsize=1)
def prompt_files() -> dict[str, Path]:
    """Every prompt file in the package, keyed by prompt id, in stage order."""
    paths = sorted(PACKAGE_DIR.glob("agent_*/stage_*/prompt*.md"), key=lambda p: (p.parent.name, p.name))
    return {prompt_id(p): p for p in paths}


@lru_cache(maxsize=128)
def _load(name: str) -> tuple[str, str, str]:
    raw = prompt_files()[name].read_text()
    h = hashlib.sha256(raw.encode()).hexdigest()[:12]
    if "---user---" in raw:
        sys_part, user_part = raw.split("---user---", 1)
        sys_part = sys_part.replace("---system---", "", 1).strip()
    else:
        sys_part, user_part = "", raw
    return sys_part, user_part.strip(), h


def render_prompt(name: str, variables: dict[str, Any]) -> tuple[str, str, str]:
    """Render prompt ``name`` (a prompt id) with ``variables``; returns (system, user, prompt hash)."""
    sys_t, user_t, h = _load(name)
    system = _env.from_string(sys_t).render(**variables) if sys_t else ""
    user = _env.from_string(user_t).render(**variables)
    return system, user, h


def prompt_hashes() -> dict[str, str]:
    """Prompt id -> 12-character hash of the prompt file, for every prompt in the package."""
    return {pid: hashlib.sha256(p.read_bytes()).hexdigest()[:12] for pid, p in prompt_files().items()}
