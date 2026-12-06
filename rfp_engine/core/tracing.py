"""Langfuse tracing with a no-op fallback (the system runs fine without keys).

One Langfuse trace per run. Stages are spans; every LLM call is a generation (model, tokens, cost,
prompt name/hash). Gate results and deterministic checks are posted as scores.
Trace context is passed explicitly so it survives thread pools.
"""

from __future__ import annotations

import contextlib
import logging
import os
import threading
from collections.abc import Iterator
from typing import Any

log = logging.getLogger(__name__)


class _Noop:
    def update(self, **_: Any) -> None: ...

    @property
    def id(self) -> str:
        return ""


class Tracer:
    def __init__(self, run_id: str, run_name: str, metadata: dict[str, Any] | None = None):
        self.run_id = run_id
        self.enabled = bool(os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY")) and os.environ.get("RFP_TRACING", "1") != "0"
        self.trace_id: str | None = None
        self._local = threading.local()
        self._client = None
        self._root_cm = None
        self._root = None
        if self.enabled:
            try:
                from langfuse import get_client

                self._client = get_client()
                self.trace_id = self._client.create_trace_id(seed=run_id)
                self._root_cm = self._client.start_as_current_observation(
                    trace_context={"trace_id": self.trace_id},
                    name=f"rfp_run:{run_name}",
                    as_type="agent",
                    metadata={"run_id": run_id, **(metadata or {})},
                    end_on_exit=False,
                )
                self._root = self._root_cm.__enter__()
            except Exception as e:  # never let tracing break a run
                log.warning("Langfuse disabled: %s", e)
                self.enabled = False

    # ------------------------------------------------------------------ helpers
    def _parent(self) -> dict[str, str]:
        ctx = {"trace_id": self.trace_id or ""}
        parent = getattr(self._local, "span_id", None) or (self._root.id if self._root else None)
        if parent:
            ctx["parent_span_id"] = parent
        return ctx

    @contextlib.contextmanager
    def span(self, name: str, as_type: str = "span", **meta: Any) -> Iterator[Any]:
        if not self.enabled:
            yield _Noop()
            return
        prev = getattr(self._local, "span_id", None)
        try:
            cm = self._client.start_as_current_observation(trace_context=self._parent(), name=name, as_type=as_type, metadata=meta or None)
        except Exception as e:
            log.debug("span failed: %s", e)
            yield _Noop()
            return
        with cm as s:
            self._local.span_id = s.id
            try:
                yield s
            finally:
                self._local.span_id = prev

    def bind_parent(self, span_id: str | None) -> None:
        """Call inside a worker thread so its generations nest under the given stage span."""
        self._local.span_id = span_id

    def current_span_id(self) -> str | None:
        return getattr(self._local, "span_id", None)

    @contextlib.contextmanager
    def generation(self, name: str, model: str, input: Any, metadata: dict[str, Any] | None = None) -> Iterator[Any]:
        if not self.enabled:
            yield _Noop()
            return
        try:
            cm = self._client.start_as_current_observation(
                trace_context=self._parent(), name=name, as_type="generation", model=model, input=input, metadata=metadata
            )
        except Exception as e:
            log.debug("generation failed: %s", e)
            yield _Noop()
            return
        with cm as g:
            yield g

    def score(self, name: str, value: float | str | bool, comment: str = "", data_type: str | None = None) -> None:
        if not self.enabled or not self.trace_id:
            return
        try:
            if isinstance(value, bool):
                value, data_type = (1.0 if value else 0.0), "BOOLEAN"
            self._client.create_score(trace_id=self.trace_id, name=name, value=value, comment=comment or None, data_type=data_type)
        except Exception as e:
            log.debug("score failed: %s", e)

    def finish(self, output: Any = None) -> None:
        if not self.enabled:
            return
        try:
            if self._root is not None:
                self._root.update(output=output)
                self._root_cm.__exit__(None, None, None)
                self._root.end()
            self._client.flush()
        except Exception as e:
            log.debug("finish failed: %s", e)

    def url(self) -> str | None:
        if not self.enabled or not self.trace_id:
            return None
        try:
            return self._client.get_trace_url(trace_id=self.trace_id)
        except Exception:
            return None
