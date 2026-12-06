"""LLMClient: the single gateway for every model call (OpenRouter, OpenAI-compatible API).

* role -> model mapping from config.yaml (profiles via RFP_PROFILE, e.g. "dev")
* strict JSON-schema structured output from a Pydantic model, validated client-side,
  one repair attempt with the validation error fed back
* exact per-call cost from OpenRouter usage accounting -> llm_calls.jsonl + RunEvent + budget guard
* content-addressed disk cache (reproducibility + cheap re-runs); RFP_LLM_CACHE=0 disables
* Langfuse generation per call
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, TypeVar

import yaml
from dotenv import load_dotenv
from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI, RateLimitError
from pydantic import BaseModel, ValidationError

from rfp_engine.core.runstore import ROOT, RunStore
from rfp_engine.core.schemas.run import LLMCallRecord
from rfp_engine.core.tracing import Tracer

from .prompts import render_prompt

load_dotenv(ROOT / ".env")
log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

OPENROUTER_URL = "https://openrouter.ai/api/v1"
CACHE_DIR = Path(os.environ.get("RFP_CACHE_DIR", ROOT / "cache" / "llm"))
UNSUPPORTED_KEYWORDS = {
    "minLength", "maxLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
    "maxItems", "pattern", "format", "default", "multipleOf", "uniqueItems",
}


class BudgetExceeded(RuntimeError):
    pass


class LLMError(RuntimeError):
    pass


def load_config() -> dict[str, Any]:
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    profile = os.environ.get("RFP_PROFILE")
    if profile and profile in cfg.get("profiles", {}):
        prof = cfg["profiles"][profile]
        cfg["models"] = {**cfg["models"], **prof.get("models", {})}
        cfg["effort"] = {**cfg.get("effort", {}), **prof.get("effort", {})}
    return cfg


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Pydantic JSON schema -> provider-strict schema (all required, no extra props, no unsupported keywords)."""
    schema = copy.deepcopy(model.model_json_schema())

    def walk(s: Any) -> None:
        """Walk a schema node. Keys inside "properties"/"$defs" are field/def NAMES, never keywords."""
        if isinstance(s, dict):
            for k in list(s.keys()):
                if k in UNSUPPORTED_KEYWORDS:
                    s.pop(k)
            if s.get("minItems", 0) > 1:
                s["minItems"] = 1
            if s.get("type") == "object" and "properties" in s:
                s["additionalProperties"] = False
                s["required"] = list(s["properties"].keys())
            if s.get("type") == "object" and "properties" not in s and "additionalProperties" in s:
                # dict[str, X] is not representable in strict mode; schemas must not use it
                raise ValueError(f"dict field in LLM schema {model.__name__}: not supported")
            for k, v in s.items():
                if k in ("properties", "$defs") and isinstance(v, dict):
                    for sub in v.values():
                        walk(sub)
                else:
                    walk(v)
        elif isinstance(s, list):
            for v in s:
                walk(v)

    walk(schema)
    return schema


class LLMClient:
    def __init__(self, store: RunStore | None = None, tracer: Tracer | None = None, max_cost_usd: float = 8.0, models: dict[str, str] | None = None):
        self.cfg = load_config()
        if models:
            self.cfg["models"].update(models)
        self.store = store
        self.tracer = tracer
        self.max_cost = max_cost_usd
        self.cost = 0.0
        self.tokens_in = 0
        self.tokens_out = 0
        self.calls = 0
        self._lock = threading.Lock()
        self.cache_enabled = os.environ.get("RFP_LLM_CACHE", "1") != "0"
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        # strip: a key pasted into a secret store often carries a trailing newline, which is illegal in an HTTP header
        # (the SDK then reports a misleading "Connection error" on every call)
        key = (os.environ.get("OPENROUTER_API_KEY") or "").strip()
        if not key:
            raise LLMError("OPENROUTER_API_KEY is not set (see .env.example)")
        self.client = OpenAI(base_url=OPENROUTER_URL, api_key=key, timeout=300, max_retries=2,
                             default_headers={"X-Title": "rfp-engine"})

    # ------------------------------------------------------------------ public API
    def model_for(self, role: str) -> str:
        return self.cfg["models"].get(role) or self.cfg["models"]["research"]

    def effort_for(self, role: str) -> str:
        eff = self.cfg.get("effort", {})
        return eff.get(role, eff.get("default", "low"))

    def structured(self, role: str, prompt: str, schema: type[T], *, stage: str, variables: dict[str, Any] | None = None,
                   max_tokens: int = 16000, call_name: str | None = None, step: str = "") -> T:
        """Render the prompt with id `prompt` (see core/llm/prompts.py) with variables, call the role's model, return a validated `schema` instance."""
        system, user, phash = render_prompt(prompt, variables or {})
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}] if system else [{"role": "user", "content": user}]
        js = strict_schema(schema)
        response_format = {"type": "json_schema", "json_schema": {"name": schema.__name__, "strict": True, "schema": js}}
        model = self.model_for(role)
        last_err: str | None = None
        for attempt in (1, 2):
            msgs = list(messages)
            if last_err:
                msgs.append({"role": "user", "content": f"Your previous output failed validation:\n{last_err}\nReturn a corrected JSON object that satisfies the schema exactly."})
            text, rec = self._call(model, msgs, role=role, stage=stage, step=step, prompt_name=prompt, prompt_hash=phash,
                                   response_format=response_format, max_tokens=max_tokens, attempt=attempt, call_name=call_name)
            try:
                return schema.model_validate_json(text)
            except ValidationError as e:
                last_err = str(e)[:3000]
                log.warning("validation failed (%s/%s): %s", stage, prompt, last_err[:300])
                self._uncache(rec)
        raise LLMError(f"{stage}/{prompt}: output failed validation twice: {last_err[:500]}")

    def text(self, role: str, prompt: str, *, stage: str, variables: dict[str, Any] | None = None, max_tokens: int = 8000,
             extra_body: dict[str, Any] | None = None, call_name: str | None = None, step: str = "") -> tuple[str, dict[str, Any]]:
        """Free-text call. Returns (text, raw_message_dict) - raw includes annotations (e.g. url_citation)."""
        system, user, phash = render_prompt(prompt, variables or {})
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}] if system else [{"role": "user", "content": user}]
        return self._call(self.model_for(role), messages, role=role, stage=stage, step=step, prompt_name=prompt, prompt_hash=phash,
                          max_tokens=max_tokens, extra_body=extra_body, call_name=call_name, return_raw=True)

    def raw(self, role: str, messages: list[dict[str, Any]], *, stage: str, max_tokens: int = 8000,
            extra_body: dict[str, Any] | None = None, tools: list[dict[str, Any]] | None = None, call_name: str | None = None,
            step: str = "", prompt: str | None = None, prompt_hash: str = "") -> tuple[str, dict[str, Any]]:
        """Escape hatch for custom message lists / tools (e.g. web search).

        Pass ``prompt`` / ``prompt_hash`` (from ``render_prompt``) when the messages were rendered from a prompt file, so the
        call record names that prompt. Neither is part of the cache key, so they never change the request.
        """
        return self._call(self.model_for(role), messages, role=role, stage=stage, step=step, prompt_name=prompt or call_name or "raw",
                          prompt_hash=prompt_hash, max_tokens=max_tokens, extra_body=extra_body, tools=tools, call_name=call_name,
                          return_raw=True)

    # ------------------------------------------------------------------ internals
    def _cache_key(self, payload: dict[str, Any]) -> str:
        return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()

    def _uncache(self, rec: dict[str, Any] | None) -> None:
        if rec and rec.get("_cache_path"):
            Path(rec["_cache_path"]).unlink(missing_ok=True)

    def _call(self, model: str, messages: list[dict[str, Any]], *, role: str, stage: str, step: str, prompt_name: str, prompt_hash: str,
              response_format: dict[str, Any] | None = None, max_tokens: int = 8000, extra_body: dict[str, Any] | None = None,
              tools: list[dict[str, Any]] | None = None, attempt: int = 1, call_name: str | None = None,
              return_raw: bool = False):
        effort = self.effort_for(role)
        body: dict[str, Any] = {"usage": {"include": True}, "reasoning": {"effort": effort}}
        if extra_body:
            body.update(extra_body)
        payload = {"model": model, "messages": messages, "response_format": response_format, "tools": tools, "body": body, "max_tokens": max_tokens}
        key = self._cache_key(payload)
        cpath = CACHE_DIR / f"{key}.json"

        if self.cache_enabled and cpath.exists():
            cached = json.loads(cpath.read_text())
            self._record(stage, step, role, model, cached.get("provider", "cache"), 0, 0, 0.0, 0.0, True, prompt_name, prompt_hash, attempt)
            raw = cached["raw"]
            raw["_cache_path"] = str(cpath)
            return cached["text"], raw

        with self._lock:
            if self.cost >= self.max_cost:
                raise BudgetExceeded(f"run budget ${self.max_cost:.2f} exhausted (spent ${self.cost:.2f})")

        # trace name: "<prompt id>[:<part>]", e.g. "05_value_model" or "04_evidence.extract:Q1" (prompt ids start with the stage id)
        name = call_name or (prompt_name if prompt_name.startswith(stage) else f"{stage}:{prompt_name}")
        tracer_cm = self.tracer.generation(name, model, messages, {"role": role, "prompt": prompt_name, "prompt_hash": prompt_hash, "effort": effort}) if self.tracer else _null()
        with tracer_cm as gen:
            t0 = time.time()
            resp = None
            cur_max = max_tokens
            for net_try in range(4):
                try:
                    kwargs: dict[str, Any] = {"model": model, "messages": messages, "max_tokens": cur_max, "extra_body": body}
                    if response_format:
                        kwargs["response_format"] = response_format
                    if tools:
                        kwargs["tools"] = tools
                    resp = self.client.chat.completions.create(**kwargs)
                    choice = resp.choices[0]
                    if choice.finish_reason == "length" and cur_max < 64000:
                        cur_max = min(cur_max * 2, 64000)
                        log.warning("%s hit max_tokens; retrying with %s", name, cur_max)
                        self._account(resp, stage, step, role, model, prompt_name, prompt_hash, attempt, time.time() - t0)
                        continue
                    break
                except (RateLimitError, APITimeoutError, APIConnectionError) as e:
                    wait = 5 * (net_try + 1)
                    cause = f" ({type(e.__cause__).__name__}: {str(e.__cause__)[:160]})" if e.__cause__ else ""
                    if "Bearer" in cause:  # never log the API key (e.g. an illegal-header error quotes the header)
                        cause = f" ({type(e.__cause__).__name__}: Authorization header rejected)"
                    log.warning("%s transient error %s%s; retry in %ss", name, type(e).__name__, cause, wait)
                    time.sleep(wait)
                except APIStatusError as e:
                    if e.status_code == 402:  # provider account out of credits: stop cleanly, like the run budget guard
                        raise BudgetExceeded(f"provider credits exhausted (HTTP 402) after ${self.cost:.2f} this run") from e
                    if e.status_code >= 500 and net_try < 3:
                        time.sleep(5 * (net_try + 1))
                        continue
                    raise LLMError(f"{name}: HTTP {e.status_code}: {str(e)[:400]}") from e
            if resp is None:
                raise LLMError(f"{name}: no response after retries")
            latency = time.time() - t0
            msg = resp.choices[0].message
            text = msg.content or ""
            raw = msg.model_dump()
            raw["provider"] = getattr(resp, "provider", None)
            cost, tin, tout = self._account(resp, stage, step, role, model, prompt_name, prompt_hash, attempt, latency)
            try:
                gen.update(output=text[:20000], usage_details={"input": tin, "output": tout}, cost_details={"total": cost})
            except Exception as e:  # noqa: BLE001 - tracing must never break a run
                log.debug("trace update failed: %s", e)

        if self.cache_enabled and text:
            cpath.write_text(json.dumps({"text": text, "raw": raw, "provider": raw.get("provider"), "model": model}))
            raw["_cache_path"] = str(cpath)
        return text, raw

    def _account(self, resp: Any, stage: str, step: str, role: str, model: str, prompt_name: str, prompt_hash: str, attempt: int, latency: float):
        u = getattr(resp, "usage", None)
        tin = int(getattr(u, "prompt_tokens", 0) or 0)
        tout = int(getattr(u, "completion_tokens", 0) or 0)
        cost = float(getattr(u, "cost", 0.0) or 0.0)
        provider = getattr(resp, "provider", None) or ""
        self._record(stage, step, role, model, provider, tin, tout, cost, latency, False, prompt_name, prompt_hash, attempt)
        return cost, tin, tout

    def _record(self, stage, step, role, model, provider, tin, tout, cost, latency, cache_hit, prompt_name, prompt_hash, attempt):
        with self._lock:
            self.cost += cost
            self.tokens_in += tin
            self.tokens_out += tout
            self.calls += 1
            total = self.cost
        rec = LLMCallRecord(stage=stage, step=step, role=role, model=model, provider=str(provider), input_tokens=tin, output_tokens=tout,
                            cost_usd=round(cost, 6), latency_s=round(latency, 2), cache_hit=cache_hit, prompt_name=prompt_name,
                            prompt_hash=prompt_hash, attempts=attempt)
        if self.store:
            self.store.append_jsonl("llm_calls.jsonl", rec)
            self.store.emit("llm_call", _agent_for(stage), stage,
                            f"{role} · {model.split('/')[-1]} · {tin}→{tout} tok · ${cost:.4f}" + (" · cache" if cache_hit else ""),
                            model=model, role=role, cost_usd=cost, total_cost_usd=round(total, 4), latency_s=round(latency, 2), cache_hit=cache_hit,
                            **({"step": step} if step else {}))


def _agent_for(stage: str) -> str:
    """The agent shown on a stage's llm_call events: the stage's owner in the registry; "system" for non-stage names."""
    from rfp_engine.registry import STAGE_BY_ID  # imported here: the registry imports every stage, and stages import this module

    s = STAGE_BY_ID.get(stage)
    return s.agent if s else "system"


class _null:
    def __enter__(self):
        from rfp_engine.core.tracing import _Noop

        return _Noop()

    def __exit__(self, *a):
        return False
