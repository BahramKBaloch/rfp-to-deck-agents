"""Run lifecycle: prepare a run, execute the graph, wrap every stage, and reuse unchanged stages in revisions.

* ``Run`` / ``GraphState``: what one run holds in memory, and the small control-flow state LangGraph carries.
  ``Run.revision_feedback`` / ``Run.parent_artifact`` let a revision run's first pass revise the parent's outputs
  for the client's change only, instead of regenerating them.
* ``stage_node()``: the wrapper around every stage's ``run()``: events, tracing span, revision reuse (input hash),
  manifest ``StageRecord`` and budget stops.
* Entry points: ``start_run`` (UI, background thread), ``run_sync`` (CLI / evals), ``revision_config`` /
  ``start_revision`` (re-run against a client change request), ``load_bundle`` (rebuild a finished run's artifacts).

Artifacts live in the RunStore (disk) and an in-memory ArtifactBundle; the LangGraph state only carries
control-flow fields (round, decision, route), so checkpoints stay tiny.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import threading
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypedDict

from langchain_core.runnables import RunnableConfig
from pydantic import TypeAdapter

from rfp_engine.agent_1_research.stage_01_intake.schema import RFPExtraction
from rfp_engine.agent_1_research.stage_02_constraints.schema import ConstraintReview
from rfp_engine.agent_1_research.stage_03_issue_tree.schema import IssueTree
from rfp_engine.agent_1_research.stage_04_evidence.schema import EvidenceItem, SourceCandidate
from rfp_engine.agent_1_research.stage_04_evidence.stage import set_pack_id
from rfp_engine.agent_1_research.stage_05_value_model.schema import BusinessCase, ValueModelDraft
from rfp_engine.agent_1_research.stage_06_realism.schema import Claim, RealismDrafts
from rfp_engine.agent_2_strategy.stage_07_storyline.schema import Storyline
from rfp_engine.agent_2_strategy.stage_08_solution.schema import SolutionPlan
from rfp_engine.agent_2_strategy.stage_09_ghost_deck.schema import GhostDeck
from rfp_engine.agent_2_strategy.stage_10_slides.schema import DeckSpec
from rfp_engine.agent_3_qa.stage_14_gate.schema import GateResult, Objection
from rfp_engine.core.briefs import CLIENT_CHANGE_OBJECTION_ID
from rfp_engine.core.context import ArtifactBundle, RunContext
from rfp_engine.core.llm.client import BudgetExceeded, LLMClient, load_config
from rfp_engine.core.llm.prompts import prompt_hashes
from rfp_engine.core.runstore import RUNS_DIR, RunStore, git_sha, new_run_id, now_iso
from rfp_engine.core.schemas.run import RunConfig, RunManifest, StageRecord
from rfp_engine.core.stage import Stage
from rfp_engine.core.tracing import Tracer

log = logging.getLogger(__name__)

# artifact name -> (bundle attribute, pydantic type): the artifacts a run's ArtifactBundle is rebuilt from
ARTIFACTS: dict[str, tuple[str, Any]] = {
    "01_extraction": ("extraction", RFPExtraction),
    "02_constraint_review": ("constraint_review", ConstraintReview),
    "03_issue_tree": ("issue_tree", IssueTree),
    "04_sources": ("sources", list[SourceCandidate]),
    "04_evidence": ("evidence", list[EvidenceItem]),
    "05_value_model": ("value_model", ValueModelDraft),
    "05_business_case": ("business_case", BusinessCase),
    "06_realism": ("realism", RealismDrafts),
    "06_claims": ("claims", list[Claim]),
    "07_storyline": ("storyline", Storyline),
    "08_solution": ("solution", SolutionPlan),
    "09_ghost_deck": ("ghost_deck", GhostDeck),
    "10_deck_spec": ("deck", DeckSpec),
}


# required_fix of the synthetic change-request objection a revision run's first pass revises the parent's outputs with
REVISION_FIX = "Update only what this client change affects; keep everything else exactly as in the previous version"


class GraphState(TypedDict, total=False):
    """The only state LangGraph carries between nodes (artifacts live on disk and in ``Run.bundle``)."""

    round: int  # QA rounds completed so far (0 before the first gate)
    decision: str  # last gate decision: pass | revise | force_exit
    route: str  # where the rework loop goes after 15_respond
    only_slides: list[str]  # slide ids to rewrite when only slides need rework


@dataclass
class Run:
    """Everything one run holds in memory while the graph executes."""

    ctx: RunContext
    bundle: ArtifactBundle | None = None
    manifest: RunManifest | None = None
    ledger: list[Objection] = field(default_factory=list)  # every objection raised so far, across rounds
    gates: list[GateResult] = field(default_factory=list)
    parent: RunStore | None = None  # parent run (revision runs only)
    parent_manifest: RunManifest | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def feedback(self, owners: set[str]) -> list[Objection]:
        """Objections the authors accepted as 'fixed' in the latest round, for the given owners."""
        if not self.ledger:
            return []
        last = max(o.round for o in self.ledger)
        return [o for o in self.ledger if o.round == last and o.status == "fixed" and o.owner in owners]

    def revision_feedback(self, owner: str, rnd: int) -> list[Objection]:
        """Revision run, first pass only: the client's change as one accepted objection for ``owner``.

        Stages that can revise a previous version (05, 08, 09, 10) get it together with the parent run's artifact,
        so they change only what the change request affects instead of regenerating everything (model noise would
        otherwise move levers, costs and slide count). Empty for normal runs and QA rounds; never in the ledger.
        """
        ex = self.bundle.extraction if self.bundle else None
        if rnd or self.parent is None or ex is None or not ex.client_changes:
            return []
        return [Objection(id=CLIENT_CHANGE_OBJECTION_ID, round=0, raised_by="deterministic", target_id="CLIENT-CHANGE", category="scope",
                          severity="major", finding="The client changed the brief after our first proposal: " + "; ".join(ex.client_changes),
                          check_used="client change request", required_fix=REVISION_FIX, owner=owner, status="fixed",
                          response="", response_evidence_ids=[])]

    def parent_artifact(self, name: str) -> Any:
        """One artifact of the parent run as its typed object (None if this is not a revision or the parent lacks it)."""
        raw = self.parent.read_artifact(name) if self.parent else None
        return None if raw is None else TypeAdapter(ARTIFACTS[name][1]).validate_python(raw)

    def update_manifest(self, **kw: Any) -> None:
        """Refresh the cost/token totals in the manifest, set any given fields, and write it to disk."""
        m = self.manifest
        llm = self.ctx.llm
        with self.lock:
            m.total_cost_usd = round(llm.cost, 4)
            m.total_input_tokens = llm.tokens_in
            m.total_output_tokens = llm.tokens_out
            m.llm_calls = llm.calls
            for k, v in kw.items():
                setattr(m, k, v)
            self.ctx.store.write_manifest(m)


_RUNS: dict[str, Run] = {}  # run id -> Run, so graph nodes can find their run from the LangGraph config


# ============================================================================ artifacts
def _load_artifact(bundle: ArtifactBundle, name: str, store: RunStore) -> bool:
    attr, tp = ARTIFACTS[name]
    raw = store.read_artifact(name)
    if raw is None:
        return False
    obj = TypeAdapter(tp).validate_python(raw)
    if name == "06_realism":
        bundle.realism = obj.items
        bundle.consistency_findings = obj.consistency_findings
    else:
        setattr(bundle, attr, obj)
    return True


def load_bundle(run_id: str) -> ArtifactBundle:
    """Rebuild a finished run's typed ArtifactBundle from runs/<id>/ (for evals, the fault suite and replays)."""
    store = RunStore(run_id, create=False)
    bundle = ArtifactBundle(rfp_text=(store.dir / "rfp.txt").read_text(), extraction=None)  # type: ignore[arg-type]
    for name in ARTIFACTS:
        _load_artifact(bundle, name, store)
    deck = store.dir / "deck" / "deck.pptx"
    bundle.deck_path = deck if deck.exists() else None
    return bundle


# ============================================================================ revision reuse
def _read_value(store: RunStore, ref: str, ctx: RunContext) -> Any:
    """The current value of one ``reads`` entry: "rfp_text", "<artifact>" or "<artifact>.<field>"."""
    if ref == "rfp_text":
        return ctx.rfp_text
    root, _, fieldname = ref.partition(".")
    data = store.read_artifact(root)
    if data is None:
        return None
    if fieldname and isinstance(data, dict):
        return data.get(fieldname)
    return data


def _input_hash(run: Run, s: Stage, feedback: list[Objection]) -> str:
    """Hash of everything a stage reads (plus its prompts and the models): equal hash = the stage would redo the same work."""
    ph = prompt_hashes()
    payload = {
        "reads": {r: _read_value(run.ctx.store, r, run.ctx) for r in s.reads if r not in ("feedback", "*")},
        "feedback": [o.model_dump(mode="json") for o in feedback],
        "prompts": {p: ph.get(p, "") for p in s.prompts},
        "models": run.ctx.config.models,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _try_reuse(run: Run, s: Stage, h: str) -> bool:
    """Copy a stage's outputs from the parent run if it ran there with the same input hash. Returns True on reuse."""
    prev = [r for r in run.parent_manifest.stages if r.stage == s.id and r.status in ("ok", "cached") and r.input_hash == h]
    if not prev:
        return False
    src, dst = run.parent, run.ctx.store
    # every output the next stages load must exist in the parent run
    if "deck/" in s.writes and not (src.deck_dir / "deck.pptx").exists():
        return False
    for art in s.writes:
        if art in ARTIFACTS and not (src.artifacts / f"{art}.json").exists():
            return False
    for art in s.writes:
        if art == "deck/":  # the render stage's deck folder: deck.pptx, deck.pdf and thumbnails
            shutil.copytree(src.deck_dir, dst.deck_dir, dirs_exist_ok=True)
            run.bundle.deck_path = dst.deck_dir / "deck.pptx"
            continue
        p = src.artifacts / f"{art}.json"
        if p.exists():
            shutil.copy2(p, dst.artifacts / p.name)
            if art in ARTIFACTS:
                _load_artifact(run.bundle, art, dst)
    return True


def _record_stage(run: Run, s: Stage, status: str, h: str, started: str, cost: float) -> None:
    """Append a StageRecord to the manifest and keep the reused / recomputed stage lists up to date."""
    m = run.manifest
    with run.lock:
        m.stages.append(StageRecord(stage=s.id, status=status, input_hash=h, started_at=started, finished_at=now_iso(), cost_usd=round(cost, 4)))
        if status == "cached" and s.id not in m.reused_stages:
            m.reused_stages.append(s.id)
        if status == "ok" and run.parent and s.id not in m.recomputed_stages and s.cacheable:
            m.recomputed_stages.append(s.id)
    run.update_manifest()


# ============================================================================ stage wrapper
def stage_node(s: Stage, impl: Callable[[Run, GraphState], dict | None]) -> Callable[[GraphState, RunnableConfig], dict]:
    """Wrap a stage's ``run(run, state)`` as a LangGraph node: events, tracing span, revision reuse, manifest record."""

    def node(state: GraphState, config: RunnableConfig) -> dict:
        run = _RUNS[config["configurable"]["run_id"]]
        ctx = run.ctx
        rnd = state.get("round", 0)
        started = now_iso()
        cost0 = ctx.llm.cost
        label = f"{s.label}" + (f" (round {rnd + 1})" if rnd and not s.cacheable else "")
        ctx.store.emit("stage_started", s.agent, s.id, label, round=rnd)
        with ctx.tracer.span(f"{s.agent}.{s.id}", as_type="agent" if s.kind != "code" else "span", round=rnd):
            # ---- revision reuse: identical inputs as the parent run -> copy its outputs
            h = ""
            if s.cacheable and rnd == 0:
                h = _input_hash(run, s, [])
                if run.parent and run.parent_manifest and _try_reuse(run, s, h):
                    if s.id == "04_evidence":  # a reused evidence stage still records which evidence pack the run uses
                        set_pack_id(run)
                    _record_stage(run, s, "cached", h, started, 0.0)
                    ctx.store.emit("stage_cached", s.agent, s.id, f"{s.label}: inputs unchanged → reused from parent run")
                    return {}
            try:
                out = impl(run, state) or {}
            except BudgetExceeded as e:
                ctx.store.emit("error", s.agent, s.id, f"Budget stop: {e}")
                _record_stage(run, s, "failed", h, started, ctx.llm.cost - cost0)
                raise
            except Exception as e:
                ctx.store.emit("error", s.agent, s.id, f"{type(e).__name__}: {e}", traceback=traceback.format_exc()[-4000:])
                _record_stage(run, s, "failed", h, started, ctx.llm.cost - cost0)
                raise
        _record_stage(run, s, "ok", h, started, ctx.llm.cost - cost0)
        ctx.store.emit("stage_finished", s.agent, s.id, f"{s.label} ✓", cost_usd=round(ctx.llm.cost - cost0, 4), round=rnd)
        return out

    node.__name__ = s.id
    return node


def _salvage_after_stop(run: Run, reason: str) -> None:
    """Budget/credit stop: keep what is consistent and say plainly what the user has. No LLM calls."""
    from rfp_engine.agent_3_qa.stage_16_finalize.traceability import evidence_register_csv

    store, b = run.ctx.store, run.bundle
    try:
        if b is not None and b.sources:
            evidence_register_csv(b.sources, b.evidence, store.exports / "evidence_register.csv")
    except Exception as e:  # noqa: BLE001 - salvage is best effort
        log.warning("evidence register export failed after stop: %s", e)
    rounds = len(run.gates)
    deck = store.deck_dir / "deck.pptx"
    if deck.exists() and rounds:
        msg = (f"Stopped ({reason}). deck/deck.pptx is the deck reviewed in QA round {rounds}; its open objections are in the "
               "QA tab. Fixes planned after that round were not applied. Re-run with the same inputs to resume from cache.")
    else:
        msg = f"Stopped ({reason}) before a deck was reviewed. Re-run with the same inputs to resume from cache."
    store.emit("warning", "system", "run", msg)


# ============================================================================ entry points
def resolve_models(profile: str | None = None, overrides: dict[str, str] | None = None) -> dict[str, str]:
    """Role -> model map from config.yaml, with an optional profile (e.g. "dev") and explicit overrides applied."""
    cfg = load_config()
    models = dict(cfg["models"])
    if profile and profile in cfg.get("profiles", {}):
        models.update(cfg["profiles"][profile].get("models", {}))
    models.update(overrides or {})
    return models


def _prepare(config: RunConfig) -> tuple[str, Run]:
    """Create the run folder, LLM client, tracer and manifest; register the Run. Returns (run id, run)."""
    from rfp_engine.agent_1_research.stage_01_intake.loader import load_rfp_text

    cfg = load_config()
    run_id = new_run_id(config.run_label or Path(config.rfp_path).parent.name or "run")
    store = RunStore(run_id)
    if not config.models:
        config.models = resolve_models()
    parent = parent_manifest = None
    text = load_rfp_text(Path(config.rfp_path))
    if config.parent_run_id:
        parent = RunStore(config.parent_run_id, create=False)
        parent_manifest = parent.manifest()
        text = (parent.dir / "rfp.txt").read_text()
        if config.change_request:
            text += ("\n\n## CLIENT CHANGE REQUEST (received after the first proposal; supersedes any conflicting statement above)\n\n"
                     + config.change_request.strip() + "\n")
    store.write_config(config)
    store.write_text("rfp.txt", text)
    tracer = Tracer(run_id, config.run_label or run_id, {"rfp": config.rfp_path, "parent": config.parent_run_id})
    llm = LLMClient(store=store, tracer=tracer, max_cost_usd=config.max_cost_usd, models=config.models)
    ctx = RunContext(store=store, llm=llm, tracer=tracer, config=config, rfp_text=text)
    manifest = RunManifest(
        run_id=run_id, parent_run_id=config.parent_run_id, label=config.run_label, rfp_path=config.rfp_path,
        rfp_hash=hashlib.sha256(text.encode()).hexdigest()[:16], created_at=now_iso(), finished_at=None, status="running",
        models=config.models, stages=[], reused_stages=[], recomputed_stages=[], gate_decisions=[], total_cost_usd=0.0,
        total_input_tokens=0, total_output_tokens=0, llm_calls=0, langfuse_trace_id=tracer.trace_id,
        evidence_pack_id=config.evidence_pack_id, git_sha=git_sha(),
    )
    store.write_manifest(manifest)
    run = Run(ctx=ctx, manifest=manifest, parent=parent, parent_manifest=parent_manifest)
    run.bundle = ArtifactBundle(rfp_text=text, extraction=None)  # type: ignore[arg-type]  # set by 01_intake
    _RUNS[run_id] = run
    _ = cfg
    return run_id, run


def _execute(run_id: str) -> None:
    """Run the graph for a prepared run; always finish the manifest and the trace, whatever happens."""
    from rfp_engine.graph import build_graph  # imported here: graph.py imports this module

    run = _RUNS[run_id]
    ctx = run.ctx
    ctx.store.emit("run_started", "system", "run", f"Run {run_id} started" + (f" (revision of {run.ctx.config.parent_run_id})" if run.parent else ""),
                   models=ctx.config.models)
    status = "completed"
    try:
        callbacks = []
        if ctx.tracer.enabled:
            try:
                from langfuse.langchain import CallbackHandler

                callbacks.append(CallbackHandler())
            except Exception as e:  # tracing must never break a run
                log.debug("langfuse callback unavailable: %s", e)
        build_graph().invoke({"round": 0}, config={"configurable": {"run_id": run_id}, "recursion_limit": 80, "callbacks": callbacks})
    except BudgetExceeded as e:
        status = "stopped"
        _salvage_after_stop(run, str(e))
    except Exception as e:  # already emitted by the stage wrapper; keep a top-level record too
        status = "failed"
        log.exception("run %s failed: %s", run_id, e)
    finally:
        run.update_manifest(status=status, finished_at=now_iso())
        ctx.store.emit("run_finished", "system", "run", f"Run {status} · ${ctx.llm.cost:.2f} · {ctx.llm.calls} LLM calls",
                       status=status, cost_usd=round(ctx.llm.cost, 4), trace_url=ctx.tracer.url())
        ctx.tracer.finish({"status": status, "cost_usd": ctx.llm.cost})


def start_run(config: RunConfig) -> str:
    """Start a run in a background thread; returns the run id immediately (UI entry point)."""
    run_id, _ = _prepare(config)
    threading.Thread(target=_execute, args=(run_id,), daemon=True, name=f"run-{run_id}").start()
    return run_id


def run_sync(config: RunConfig) -> str:
    """Blocking run (CLI / evals)."""
    run_id, _ = _prepare(config)
    _execute(run_id)
    return run_id


def revision_config(parent_run_id: str, change_request: str, options: dict | None = None) -> RunConfig:
    """Config for a revision of ``parent_run_id``: same RFP, models and limits, frozen evidence pack, plus the change request."""
    parent = RunStore(parent_run_id, create=False)
    pcfg = parent.config()
    pm = parent.manifest()
    opts = options or {}
    return RunConfig(
        rfp_path=pcfg.rfp_path, run_label=opts.get("label") or f"{pcfg.run_label or 'run'}-rev", parent_run_id=parent_run_id,
        change_request=change_request, models=opts.get("models") or pcfg.models, max_qa_rounds=opts.get("max_qa_rounds", pcfg.max_qa_rounds),
        max_cost_usd=opts.get("max_cost_usd", pcfg.max_cost_usd), evidence_mode="frozen",
        evidence_pack_id=pm.evidence_pack_id if pm else None, max_sources_per_question=pcfg.max_sources_per_question,
        max_research_questions=pcfg.max_research_questions,
    )


def start_revision(parent_run_id: str, change_request: str, options: dict | None = None) -> str:
    """Start a revision run in the background; returns its run id."""
    return start_run(revision_config(parent_run_id, change_request, options))


def runs_dir() -> Path:
    """The folder that holds every run."""
    return RUNS_DIR
