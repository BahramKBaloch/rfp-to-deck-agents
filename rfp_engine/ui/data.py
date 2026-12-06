"""Read a run directory (``runs/<run_id>/``) into typed objects for the UI.

The UI never talks to the engine directly: everything it shows comes from the files described in
``rfp_engine.core.runstore``. Any file may be missing (run in progress, failed run) - loaders return ``None``
or empty collections, and files that exist but fail validation are reported in ``RunData.errors`` so
the UI can show them instead of crashing or hiding them.

Parsing is cached per (path, mtime, size), so a 2-second auto-refresh only re-parses files that changed.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import pandas as pd
from pydantic import TypeAdapter, ValidationError

from rfp_engine.agent_1_research.stage_01_intake.schema import RFPExtraction
from rfp_engine.agent_1_research.stage_02_constraints.schema import ConstraintReview
from rfp_engine.agent_1_research.stage_03_issue_tree.schema import IssueTree
from rfp_engine.agent_1_research.stage_04_evidence.schema import EvidenceItem, SourceCandidate
from rfp_engine.agent_1_research.stage_05_value_model.schema import BusinessCase, ValueModelDraft
from rfp_engine.agent_1_research.stage_06_realism.schema import Claim, RealismDrafts
from rfp_engine.agent_2_strategy.stage_07_storyline.schema import Storyline
from rfp_engine.agent_2_strategy.stage_08_solution.schema import SolutionPlan
from rfp_engine.agent_2_strategy.stage_09_ghost_deck.schema import GhostDeck
from rfp_engine.agent_2_strategy.stage_10_slides.schema import DeckSpec
from rfp_engine.agent_3_qa.stage_12_checks.schema import CheckResult
from rfp_engine.agent_3_qa.stage_13_critique.schema import Critique
from rfp_engine.agent_3_qa.stage_14_gate.schema import GateResult, Objection
from rfp_engine.agent_3_qa.stage_16_finalize.schema import TraceabilityMatrix
from rfp_engine.core import runstore
from rfp_engine.core.schemas.run import LLMCallRecord, RunConfig, RunEvent, RunManifest

EXAMPLES_DIR = runstore.ROOT / "examples" / "rfps"

# artifact name -> schema type (TypeAdapter-compatible)
ARTIFACT_TYPES: dict[str, Any] = {
    "01_extraction": RFPExtraction,
    "01_intake_report": dict[str, Any],
    "02_constraint_review": ConstraintReview,
    "03_issue_tree": IssueTree,
    "04_sources": list[SourceCandidate],
    "04_evidence": list[EvidenceItem],
    "05_value_model": ValueModelDraft,
    "05_business_case": BusinessCase,
    "06_realism": RealismDrafts,
    "06_claims": list[Claim],
    "07_storyline": Storyline,
    "08_solution": SolutionPlan,
    "09_ghost_deck": GhostDeck,
    "10_deck_spec": DeckSpec,
    "14_objections": list[Objection],
    "14_gate_history": list[GateResult],
    "16_traceability": TraceabilityMatrix,
    "01_revision_diff": dict[str, Any],
}
# per-QA-round artifacts: <prefix><n>
ROUND_ARTIFACT_TYPES: dict[str, Any] = {
    "12_checks_round_": list[CheckResult],
    "13_critique_partner_round_": Critique,
    "13_critique_ceo_round_": Critique,
}
_ROUND_RE = re.compile(r"^(12_checks_round_|13_critique_partner_round_|13_critique_ceo_round_)(\d+)$")

STARTING_GRACE_S = 600  # a run without a manifest counts as "starting" for this long after its last write
STALLED_AFTER_S = 1800  # a "running" run with no file activity for this long lost its worker (e.g. instance restart)
StageStatus = Literal["running", "done", "cached", "failed", "skipped", "stopped"]


class ArtifactError(ValueError):
    """An artifact file exists but does not match its schema."""


# --------------------------------------------------------------------------- run data


@dataclass(frozen=True)
class RunData:
    """Everything the UI knows about one run, as typed objects. Missing pieces are ``None`` / empty."""

    run_id: str
    dir: Path
    manifest: RunManifest | None
    config: RunConfig | None
    events: list[RunEvent]
    llm_calls: list[LLMCallRecord]
    artifacts: dict[str, Any]
    errors: dict[str, str] = field(default_factory=dict)
    last_activity: float | None = None  # newest mtime (epoch s) of the run's files

    # ---- generic access
    def get(self, name: str) -> Any | None:
        """Return a loaded artifact by name, or ``None`` if it is missing or invalid."""
        return self.artifacts.get(name)

    @property
    def exists(self) -> bool:
        return self.dir.is_dir()

    @property
    def status(self) -> str:
        """Run status from the manifest (``stalled`` if it says running but nothing was written for
        ``STALLED_AFTER_S``); without a manifest: ``starting`` if recently active, else ``incomplete``."""
        idle = time.time() - self.last_activity if self.last_activity is not None else float("inf")
        if self.manifest:
            return "stalled" if self.manifest.status == "running" and idle > STALLED_AFTER_S else self.manifest.status
        return "starting" if idle < STARTING_GRACE_S else "incomplete"

    @property
    def is_running(self) -> bool:
        return self.status in ("running", "starting")

    # ---- typed accessors for the artifacts every tab uses
    @property
    def extraction(self) -> RFPExtraction | None:
        return self.get("01_extraction")

    @property
    def sources(self) -> list[SourceCandidate]:
        return self.get("04_sources") or []

    @property
    def evidence(self) -> list[EvidenceItem]:
        return self.get("04_evidence") or []

    @property
    def claims(self) -> list[Claim]:
        return self.get("06_claims") or []

    @property
    def value_model(self) -> ValueModelDraft | None:
        return self.get("05_value_model")

    @property
    def business_case(self) -> BusinessCase | None:
        return self.get("05_business_case")

    @property
    def realism(self) -> RealismDrafts | None:
        return self.get("06_realism")

    @property
    def deck_spec(self) -> DeckSpec | None:
        return self.get("10_deck_spec")

    @property
    def objections(self) -> list[Objection]:
        return self.get("14_objections") or []

    @property
    def gate_history(self) -> list[GateResult]:
        return self.get("14_gate_history") or []

    @property
    def traceability(self) -> TraceabilityMatrix | None:
        return self.get("16_traceability")

    @property
    def currency(self) -> str:
        """Reporting currency: business case first, then the extracted client profile."""
        if self.business_case and self.business_case.currency:
            return self.business_case.currency
        if self.extraction and self.extraction.client.currency:
            return self.extraction.client.currency
        return ""

    # ---- QA rounds
    @property
    def qa_rounds(self) -> list[int]:
        """Sorted QA round numbers for which any per-round artifact or gate result exists."""
        rounds = {int(m.group(2)) for name in self.artifacts if (m := _ROUND_RE.match(name))}
        rounds.update(g.round for g in self.gate_history)
        return sorted(rounds)

    def checks(self, round_no: int) -> list[CheckResult]:
        """Deterministic check results for one QA round (empty if not written)."""
        return self.get(f"12_checks_round_{round_no}") or []

    def critique(self, persona: Literal["partner", "ceo"], round_no: int) -> Critique | None:
        """One critic persona's critique for one QA round."""
        return self.get(f"13_critique_{persona}_round_{round_no}")

    # ---- deck files
    @property
    def thumbnails(self) -> list[Path]:
        d = self.dir / "deck" / "thumbs"
        return sorted(d.glob("*.png")) if d.is_dir() else []

    def deck_file(self, ext: Literal["pptx", "pdf"]) -> Path | None:
        """Path to ``deck/deck.<ext>`` if it exists."""
        p = self.dir / "deck" / f"deck.{ext}"
        return p if p.is_file() else None

    @property
    def exports(self) -> list[Path]:
        d = self.dir / "exports"
        return sorted(d.glob("*.csv")) if d.is_dir() else []


def runs_root(runs_dir: Path | None = None) -> Path:
    """The runs directory (``RFP_RUNS_DIR`` or ``<repo>/runs``) unless overridden."""
    return runs_dir if runs_dir is not None else runstore.RUNS_DIR


def load_run(run_id: str, runs_dir: Path | None = None) -> RunData:
    """Load every readable file of ``runs/<run_id>/``. Never raises for missing or invalid files."""
    d = runs_root(runs_dir) / run_id
    errors: dict[str, str] = {}
    manifest = _load_optional(d / "manifest.json", RunManifest, "manifest", errors)
    config = _load_optional(d / "config.json", RunConfig, "config", errors)
    events = _load_jsonl(d / "events.jsonl", RunEvent, "events", errors)
    calls = _load_jsonl(d / "llm_calls.jsonl", LLMCallRecord, "llm_calls", errors)
    artifacts: dict[str, Any] = {}
    adir = d / "artifacts"
    if adir.is_dir():
        for p in sorted(adir.glob("*.json")):
            name = p.stem
            if artifact_type(name) is None:
                continue
            try:
                artifacts[name] = load_artifact(d, name)
            except ArtifactError as e:
                errors[name] = str(e)
    return RunData(run_id=run_id, dir=d, manifest=manifest, config=config, events=events, llm_calls=calls,
                   artifacts=artifacts, errors=errors, last_activity=_last_activity(d))


def _last_activity(run_dir: Path) -> float | None:
    paths = [run_dir, run_dir / "events.jsonl", run_dir / "llm_calls.jsonl", run_dir / "manifest.json", run_dir / "artifacts"]
    times = [p.stat().st_mtime for p in paths if p.exists()]
    return max(times) if times else None


def artifact_type(name: str) -> Any | None:
    """Schema type for an artifact name (including ``12_checks_round_<n>`` etc.), or ``None`` if unknown."""
    if name in ARTIFACT_TYPES:
        return ARTIFACT_TYPES[name]
    m = _ROUND_RE.match(name)
    return ROUND_ARTIFACT_TYPES[m.group(1)] if m else None


def load_artifact(run_dir: Path, name: str) -> Any | None:
    """Load and validate one artifact. Returns ``None`` if missing; raises ``ArtifactError`` if invalid."""
    p = run_dir / "artifacts" / f"{name}.json"
    if not p.is_file():
        return None
    tp = artifact_type(name)
    if tp is None:
        raise ArtifactError(f"unknown artifact '{name}'")
    st = p.stat()
    return _parse_artifact(str(p), st.st_mtime_ns, st.st_size, name)


@lru_cache(maxsize=1024)
def _parse_artifact(path: str, mtime_ns: int, size: int, name: str) -> Any:
    try:
        return TypeAdapter(artifact_type(name)).validate_json(Path(path).read_bytes())
    except ValidationError as e:
        raise ArtifactError(f"{name}.json does not match its schema: {e.error_count()} error(s); first: {e.errors()[0]['msg']} "
                            f"at {'.'.join(str(x) for x in e.errors()[0]['loc'])}") from e


def _load_optional(path: Path, model: Any, label: str, errors: dict[str, str]) -> Any | None:
    if not path.is_file():
        return None
    st = path.stat()
    try:
        return _parse_json_file(str(path), st.st_mtime_ns, st.st_size, model)
    except ValidationError as e:
        errors[label] = f"{path.name} is invalid: {e.errors()[0]['msg']}"
        return None


@lru_cache(maxsize=256)
def _parse_json_file(path: str, mtime_ns: int, size: int, model: Any) -> Any:
    return TypeAdapter(model).validate_json(Path(path).read_bytes())


def _load_jsonl(path: Path, model: Any, label: str, errors: dict[str, str]) -> list[Any]:
    if not path.is_file():
        return []
    st = path.stat()
    items, bad = _parse_jsonl(str(path), st.st_mtime_ns, st.st_size, model)
    if bad:
        errors[label] = f"{path.name}: {bad} unreadable line(s) skipped"
    return list(items)


@lru_cache(maxsize=128)
def _parse_jsonl(path: str, mtime_ns: int, size: int, model: Any) -> tuple[tuple[Any, ...], int]:
    """Parse a JSONL file. A partially written final line (writer mid-append) is ignored, not counted."""
    adapter = TypeAdapter(model)
    text = Path(path).read_bytes().decode("utf-8", errors="replace")  # a writer may be mid-way through a multi-byte char
    lines = text.split("\n")
    partial_tail = not text.endswith("\n")
    out: list[Any] = []
    bad = 0
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            out.append(adapter.validate_json(line))
        except ValidationError:
            if not (partial_tail and i == len(lines) - 1):
                bad += 1
    return tuple(out), bad


# --------------------------------------------------------------------------- run listing


def list_run_manifests() -> list[RunManifest]:
    """All runs with a manifest, newest first (by ``created_at``)."""
    return sorted(runstore.list_runs(), key=lambda m: m.created_at, reverse=True)


# --------------------------------------------------------------------------- derived views


@dataclass(frozen=True)
class StageState:
    """One stage on the progress strip."""

    name: str  # stage id, e.g. "05_value_model"
    status: StageStatus
    agent: str
    started_at: str | None
    finished_at: str | None


_EVENT_STATUS: dict[str, StageStatus] = {"stage_started": "running", "stage_finished": "done", "stage_cached": "cached"}
_MANIFEST_STATUS: dict[str, StageStatus] = {"ok": "done", "cached": "cached", "failed": "failed", "skipped": "skipped"}


def stage_timeline(run: RunData) -> list[StageState]:
    """Stage states in order of first appearance, derived from events and refined by the manifest."""
    states: dict[str, dict[str, Any]] = {}
    for ev in run.events:
        if not ev.stage:
            continue
        st = states.setdefault(ev.stage, {"status": None, "agent": ev.agent, "started": None, "finished": None})
        if ev.type in _EVENT_STATUS:
            st["status"] = _EVENT_STATUS[ev.type]
            if ev.type == "stage_started":
                st["started"] = st["started"] or ev.ts
                st["finished"] = None
            else:
                st["finished"] = ev.ts
            if ev.type != "stage_cached" and ev.agent != "system":
                st["agent"] = ev.agent
        elif ev.type == "error":
            st["status"] = "failed"
    if run.manifest:
        for rec in run.manifest.stages:
            st = states.setdefault(rec.stage, {"status": None, "agent": "system", "started": None, "finished": None})
            if st["status"] != "running" or rec.status == "failed":
                st["status"] = _MANIFEST_STATUS[rec.status]
            st["started"] = st["started"] or rec.started_at or None
            st["finished"] = st["finished"] or rec.finished_at or None
    out: list[StageState] = []
    for name, st in states.items():
        status = st["status"]
        if status is None:
            continue
        if status == "running" and not run.is_running:
            status = "done" if run.status == "completed" else ("stopped" if run.status == "stopped" else "failed")
        out.append(StageState(name=name, status=status, agent=st["agent"], started_at=st["started"], finished_at=st["finished"]))
    return out


def parse_ts(ts: str | None) -> datetime | None:
    """Parse an ISO timestamp (timezone-aware; naive values are treated as UTC)."""
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def elapsed_seconds(run: RunData, now: datetime | None = None) -> float | None:
    """Wall-clock duration: start -> finish (or -> now while running, or -> last event otherwise)."""
    start = parse_ts(run.manifest.created_at) if run.manifest else None
    if start is None and run.events:
        start = parse_ts(run.events[0].ts)
    if start is None:
        return None
    end = parse_ts(run.manifest.finished_at) if run.manifest else None
    if end is None:
        end = (now or datetime.now(UTC)) if run.is_running else (parse_ts(run.events[-1].ts) if run.events else None)
    return max(0.0, (end - start).total_seconds()) if end else None


def run_cost(run: RunData) -> float:
    """Cost so far: the larger of the manifest total and the sum of logged calls (the manifest may lag)."""
    logged = sum(c.cost_usd for c in run.llm_calls)
    return max(logged, run.manifest.total_cost_usd if run.manifest else 0.0)


def llm_call_count(run: RunData) -> int:
    """Number of model calls so far (manifest or call log, whichever is ahead)."""
    return max(len(run.llm_calls), run.manifest.llm_calls if run.manifest else 0)


def gate_outcome(run: RunData) -> str | None:
    """Latest gate decision from gate history, the manifest, or gate events (in that order)."""
    if run.gate_history:
        return run.gate_history[-1].decision
    if run.manifest and run.manifest.gate_decisions:
        return run.manifest.gate_decisions[-1]
    for ev in reversed(run.events):
        if ev.type == "gate_decision":
            return str(ev.data.get("decision", ev.message))
    return None


def client_name(run: RunData) -> str:
    """Best available display name for the run's client."""
    if run.extraction and run.extraction.client.name:
        return run.extraction.client.name
    if run.deck_spec and run.deck_spec.client_name:
        return run.deck_spec.client_name
    if run.manifest and run.manifest.label:
        return run.manifest.label
    return run.run_id


def langfuse_url(manifest: RunManifest | None) -> str | None:
    """Link to the run's Langfuse trace, if the run has a trace id and a Langfuse base URL is configured."""
    if not manifest or not manifest.langfuse_trace_id:
        return None
    base = os.environ.get("LANGFUSE_BASE_URL") or os.environ.get("LANGFUSE_HOST")
    if not base:
        return None
    return f"{base.rstrip('/')}/trace/{manifest.langfuse_trace_id}"


def constraint_check_status(run: RunData) -> dict[str, str]:
    """Constraint id -> ``pass`` / ``fail`` from the latest round's compiled-constraint checks.

    A dedicated compiled check (``check_id`` ending in ``:<constraint id>``, e.g. ``D5:C-01``) decides the
    status. Without one, any check that lists the constraint in its ``target_ids`` counts (a fail wins).
    Constraints not targeted by any check are absent from the result (the UI shows them as not yet checked).
    """
    if not run.qa_rounds or not run.extraction:
        return {}
    checks = run.checks(run.qa_rounds[-1])
    ids = {c.id for c in run.extraction.constraints}
    out: dict[str, str] = {}
    for chk in checks:
        for tid in chk.target_ids:
            if tid in ids and out.get(tid) != "fail":
                out[tid] = "pass" if chk.passed else "fail"
    for chk in checks:
        cid = chk.check_id.rpartition(":")[2]
        if ":" in chk.check_id and cid in ids:
            out[cid] = "pass" if chk.passed else "fail"
    return out


@dataclass(frozen=True)
class TraceLinks:
    """Everything linked to one requirement in the traceability matrix."""

    claims: list[Claim]
    evidence: list[EvidenceItem]
    slides: list[tuple[str, str]]  # (slide id, action title)
    missing_ids: list[str]  # ids in the matrix that resolve to nothing in the run's artifacts


def trace_links(run: RunData, requirement_id: str) -> TraceLinks:
    """Resolve the claims -> evidence -> slides chain for one requirement."""
    tm = run.traceability
    row = next((r for r in tm.rows if r.requirement_id == requirement_id), None) if tm else None
    if row is None:
        return TraceLinks(claims=[], evidence=[], slides=[], missing_ids=[])
    claims_by_id = {c.id: c for c in run.claims}
    ev_by_id = {e.id: e for e in run.evidence}
    slides_by_id = {s.id: s.action_title for s in run.deck_spec.slides} if run.deck_spec else {}
    claims = [claims_by_id[i] for i in row.claim_ids if i in claims_by_id]
    ev_ids = list(dict.fromkeys(row.evidence_ids + [e for c in claims for e in c.evidence_ids]))
    evidence = [ev_by_id[i] for i in ev_ids if i in ev_by_id]
    slides = [(i, slides_by_id[i]) for i in row.slide_ids if i in slides_by_id]
    missing = [i for i in row.claim_ids if i not in claims_by_id] + [i for i in ev_ids if i not in ev_by_id] + [
        i for i in row.slide_ids if i not in slides_by_id
    ]
    return TraceLinks(claims=claims, evidence=evidence, slides=slides, missing_ids=missing)


def cost_table(calls: list[LLMCallRecord]) -> pd.DataFrame:
    """LLM calls aggregated by stage id and model: calls, cache hits, tokens, cost, latency."""
    cols = ["stage", "model", "calls", "cache_hits", "input_tokens", "output_tokens", "cost_usd", "avg_latency_s", "total_latency_s"]
    if not calls:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame([c.model_dump() for c in calls])
    agg = (
        df.groupby(["stage", "model"], sort=False)
        .agg(calls=("model", "size"), cache_hits=("cache_hit", "sum"), input_tokens=("input_tokens", "sum"),
             output_tokens=("output_tokens", "sum"), cost_usd=("cost_usd", "sum"), avg_latency_s=("latency_s", "mean"),
             total_latency_s=("latency_s", "sum"))
        .reset_index()
    )
    return agg[cols].sort_values("cost_usd", ascending=False, ignore_index=True)


# --------------------------------------------------------------------------- examples & revision hints


def list_examples() -> dict[str, Path]:
    """Example slug -> path of its ``rfp.md`` (from ``examples/rfps/*/rfp.md``)."""
    if not EXAMPLES_DIR.is_dir():
        return {}
    return {p.parent.name: p for p in sorted(EXAMPLES_DIR.glob("*/rfp.md"))}


def example_dir_for(rfp_path: str) -> Path | None:
    """The example folder a run's RFP came from, or ``None`` if it was not an example."""
    if not rfp_path:
        return None
    p = Path(rfp_path)
    p = (p if p.is_absolute() else runstore.ROOT / p).resolve()
    examples = EXAMPLES_DIR.resolve()
    return p.parent if examples in p.parents else None


_INTERNAL_SECTION = re.compile(r"^#{1,6}\s.*(not sent to client|expected impact)", re.IGNORECASE | re.MULTILINE)


def revision_hint(run: RunData) -> str:
    """Pre-fill for the change-request box: the example's ``revision.md`` without evaluator-only sections."""
    ex = example_dir_for(run.config.rfp_path if run.config else (run.manifest.rfp_path if run.manifest else ""))
    if ex is None or not (ex / "revision.md").is_file():
        return ""
    text = (ex / "revision.md").read_text()
    m = _INTERNAL_SECTION.search(text)
    return (text[: m.start()] if m else text).strip()
