"""Run directory layout + event stream. The UI reads ONLY what is written here.

runs/<run_id>/
  manifest.json            RunManifest (updated as the run progresses)
  config.json              RunConfig
  events.jsonl             RunEvent stream (append-only)
  llm_calls.jsonl          LLMCallRecord per model call
  rfp.txt                  normalised RFP text
  artifacts/<name>.json    stage outputs, named after the stage that wrote them (01_extraction, 03_issue_tree, 05_value_model, ...)
  deck/deck.pptx, deck.pdf, thumbs/slide-01.png ...
  exports/evidence_register.csv, traceability.csv
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from rfp_engine.core.schemas.run import RunConfig, RunEvent, RunManifest

ROOT = Path(os.environ.get("RFP_ENGINE_HOME", Path(__file__).resolve().parents[2]))  # the repository folder
RUNS_DIR = Path(os.environ.get("RFP_RUNS_DIR", ROOT / "runs"))
EVIDENCE_DIR = Path(os.environ.get("RFP_EVIDENCE_DIR", ROOT / "evidence_store"))


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def new_run_id(label: str = "") -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    slug = "".join(c if c.isalnum() else "-" for c in label.lower()).strip("-")[:30]
    return f"{stamp}-{slug}" if slug else stamp


def git_sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, stderr=subprocess.DEVNULL).decode().strip()
    except Exception:
        return "unknown"


class RunStore:
    """Thread-safe writer for one run directory."""

    def __init__(self, run_id: str, create: bool = True):
        self.run_id = run_id
        self.dir = RUNS_DIR / run_id
        self.artifacts = self.dir / "artifacts"
        self.deck_dir = self.dir / "deck"
        self.exports = self.dir / "exports"
        if create:
            for d in (self.artifacts, self.deck_dir, self.exports):
                d.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._seq = self._count_events()

    # ------------------------------------------------------------------ events
    def _count_events(self) -> int:
        p = self.dir / "events.jsonl"
        if not p.exists():
            return 0
        with p.open() as f:
            return sum(1 for _ in f)

    def emit(self, type: str, agent: str, stage: str, message: str, **data: Any) -> RunEvent:
        with self._lock:
            self._seq += 1
            ev = RunEvent(seq=self._seq, ts=now_iso(), type=type, agent=agent, stage=stage, message=message, data=_jsonable(data))
            with (self.dir / "events.jsonl").open("a") as f:
                f.write(ev.model_dump_json() + "\n")
        return ev

    def events(self, after_seq: int = 0) -> list[RunEvent]:
        p = self.dir / "events.jsonl"
        if not p.exists():
            return []
        out = []
        with p.open() as f:
            for line in f:
                if line.strip():
                    ev = RunEvent.model_validate_json(line)
                    if ev.seq > after_seq:
                        out.append(ev)
        return out

    # ------------------------------------------------------------------ artifacts
    def write_artifact(self, name: str, obj: BaseModel | dict | list) -> Path:
        p = self.artifacts / f"{name}.json"
        with self._lock:
            p.write_text(_dump(obj))
        return p

    def read_artifact(self, name: str, model: type[BaseModel] | None = None):
        p = self.artifacts / f"{name}.json"
        if not p.exists():
            return None
        if model is not None:
            return model.model_validate_json(p.read_text())
        return json.loads(p.read_text())

    def has_artifact(self, name: str) -> bool:
        return (self.artifacts / f"{name}.json").exists()

    def write_text(self, rel: str, text: str) -> Path:
        p = self.dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p

    def append_jsonl(self, rel: str, obj: BaseModel | dict) -> None:
        line = obj.model_dump_json() if isinstance(obj, BaseModel) else json.dumps(_jsonable(obj))
        with self._lock, (self.dir / rel).open("a") as f:
            f.write(line + "\n")

    # ------------------------------------------------------------------ config / manifest
    def write_config(self, cfg: RunConfig) -> None:
        (self.dir / "config.json").write_text(cfg.model_dump_json(indent=2))

    def config(self) -> RunConfig:
        return RunConfig.model_validate_json((self.dir / "config.json").read_text())

    def write_manifest(self, m: RunManifest) -> None:
        with self._lock:
            (self.dir / "manifest.json").write_text(m.model_dump_json(indent=2))

    def manifest(self) -> RunManifest | None:
        p = self.dir / "manifest.json"
        return RunManifest.model_validate_json(p.read_text()) if p.exists() else None


def list_runs() -> list[RunManifest]:
    if not RUNS_DIR.exists():
        return []
    out = []
    for d in sorted(RUNS_DIR.iterdir(), reverse=True):
        p = d / "manifest.json"
        if p.exists():
            try:
                out.append(RunManifest.model_validate_json(p.read_text()))
            except Exception:
                continue
    return out


def _jsonable(x: Any) -> Any:
    if isinstance(x, BaseModel):
        return x.model_dump(mode="json")
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    if isinstance(x, (str, int, float, bool)) or x is None:
        return x
    return str(x)


def _dump(obj: Any) -> str:
    if isinstance(obj, BaseModel):
        return obj.model_dump_json(indent=2)
    return json.dumps(_jsonable(obj), indent=2)
