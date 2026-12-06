"""Run-level records: run config, events (the UI contract), the LLM call log and the run manifest."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from .common import Strict

EventType = Literal[
    "run_started",
    "stage_started",
    "stage_finished",
    "stage_cached",  # reused from cache (revision runs)
    "agent_message",  # human-readable narration from an agent ("Research: 14 candidate sources found")
    "llm_call",
    "artifact_written",
    "check_result",
    "objection_raised",
    "objection_resolved",
    "gate_decision",
    "warning",
    "error",
    "run_finished",
]

# Who speaks in an event: the agent that owns the stage (see registry.py), or "system" for run-level events.
# "value" and "render" are only found in runs recorded before every event used its stage's owner; they stay valid so
# those runs can still be read.
AgentName = Literal["system", "research", "strategy", "qa", "value", "render"]


class RunEvent(Strict):
    seq: int
    ts: str  # ISO timestamp
    type: EventType
    agent: AgentName
    stage: str  # stage id (e.g. "05_value_model"), or "run" for run-level events; sub-steps go in data["step"]
    message: str
    data: dict[str, Any] = Field(default_factory=dict)


class LLMCallRecord(Strict):
    stage: str  # stage id, e.g. "04_evidence"
    role: str
    model: str
    provider: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_s: float
    cache_hit: bool
    prompt_name: str
    prompt_hash: str
    attempts: int
    step: str = ""  # sub-step inside the stage, e.g. "screen"


class RunConfig(Strict):
    rfp_path: str
    run_label: str = ""
    parent_run_id: str | None = None
    change_request: str = ""  # free-text revision instruction (revision runs)
    models: dict[str, str] = Field(default_factory=dict)  # role -> model id
    max_qa_rounds: int = 3
    max_cost_usd: float = 8.0  # hard stop for one run
    evidence_mode: Literal["live", "frozen"] = "live"
    evidence_pack_id: str | None = None  # reuse a frozen pack
    max_sources_per_question: int = 4
    max_research_questions: int = 10


class StageRecord(Strict):
    stage: str
    status: Literal["ok", "cached", "failed", "skipped"]
    input_hash: str
    started_at: str
    finished_at: str
    cost_usd: float


class RunManifest(Strict):
    run_id: str
    parent_run_id: str | None
    label: str
    rfp_path: str
    rfp_hash: str
    created_at: str
    finished_at: str | None
    status: Literal["running", "completed", "failed", "stopped"]
    models: dict[str, str]
    stages: list[StageRecord]
    reused_stages: list[str]
    recomputed_stages: list[str]
    gate_decisions: list[str]
    total_cost_usd: float
    total_input_tokens: int
    total_output_tokens: int
    llm_calls: int
    langfuse_trace_id: str | None
    evidence_pack_id: str | None
    git_sha: str
