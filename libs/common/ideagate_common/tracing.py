"""Trace records for every agent step, tool call and model call (M13).

Records go to stdout as JSON lines (``kubectl logs`` shows them) and, in the
background, to the AgenticOps service, which stores them per run. Tracing
never blocks or fails the work it observes: if M13 is down, records are
counted as dropped and the request carries on.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Any

from . import settings
from .context import parent_step_var, run_id_var
from .metrics import REGISTRY
from .schemas import TraceKind, TraceRecord

log = logging.getLogger("ideagate.trace")

TRACE_EMITTED = REGISTRY.counter("ideagate_trace_records_total", "Trace records emitted")
TRACE_DROPPED = REGISTRY.counter("ideagate_trace_records_dropped_total", "Trace records M13 did not accept")
AGENT_LATENCY = REGISTRY.histogram("ideagate_agent_step_seconds", "Latency per agent step")
LLM_COST = REGISTRY.counter("ideagate_llm_cost_usd_total", "Model spend in USD")
LLM_TOKENS = REGISTRY.counter("ideagate_llm_tokens_total", "Model tokens")


def new_step_id(service: str) -> str:
    return f"{service[:5]}-{uuid.uuid4().hex[:10]}"


def clip(value: Any, limit: int) -> Any:
    if value is None:
        return None
    if isinstance(value, dict | list):
        text = json.dumps(value, default=str)
        return value if len(text) <= limit else text[:limit] + "…"
    text = str(value)
    return text if len(text) <= limit else text[:limit] + "…"


class _Sink:
    """Buffers records and posts them to M13 in small batches."""

    def __init__(self) -> None:
        self._buffer: list[dict[str, Any]] = []
        self._flushing: asyncio.Task[None] | None = None

    def emit(self, record: TraceRecord) -> None:
        payload = record.model_dump(mode="json")
        TRACE_EMITTED.inc(service=record.service)
        if settings.env_bool("TRACE_STDOUT", True):
            log.info("trace", extra={"trace": payload})
        if record.run_id == "-":
            return
        from .http import is_configured  # local import: http imports nothing from here

        if not is_configured("agentops") or settings.env("SERVICE_NAME") == "agentops":
            return
        self._buffer.append(payload)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._flushing is None or self._flushing.done() or self._flushing.get_loop() is not loop:
            self._flushing = loop.create_task(self._flush_later())

    async def _flush_later(self) -> None:
        await asyncio.sleep(0.05)
        await self.flush()

    async def flush(self) -> None:
        from .http import ServiceClient

        while self._buffer:
            batch, self._buffer = self._buffer[:200], self._buffer[200:]
            try:
                await ServiceClient("agentops", timeout=3, retries=0).post("/trace", json=batch)
            except Exception as exc:  # noqa: BLE001 - tracing must never break the caller
                TRACE_DROPPED.inc(len(batch))
                log.debug("trace flush failed: %s", exc)

    async def drain(self) -> None:
        task = self._flushing
        if task is not None and task.get_loop() is asyncio.get_running_loop():
            with suppress(Exception):
                await task
        self._flushing = None
        await self.flush()


SINK = _Sink()


class Step:
    def __init__(self, kind: TraceKind, agent: str, tool: str | None, input: Any, model: str | None) -> None:
        self.kind = kind
        self.agent = agent
        self.tool = tool
        self.input = input
        self.model = model
        self.output: Any = None
        self.tokens_in = 0
        self.tokens_out = 0
        self.cost_usd = 0.0
        self.retries = 0
        self.cache_hit = False
        self.error: str | None = None
        self.step_id = ""


class Tracer:
    def __init__(self, service: str, agent: str | None = None, *, clip_chars: int = 2000) -> None:
        self.service = service
        self.agent = agent or service
        self.clip_chars = clip_chars

    @asynccontextmanager
    async def step(
        self,
        kind: TraceKind,
        *,
        agent: str | None = None,
        tool: str | None = None,
        input: Any = None,
        model: str | None = None,
    ) -> AsyncIterator[Step]:
        step = Step(kind, agent or self.agent, tool, input, model)
        step.step_id = new_step_id(self.service)
        parent = parent_step_var.get()
        token = parent_step_var.set(step.step_id)
        started = time.perf_counter()
        try:
            yield step
        except Exception as exc:
            step.error = f"{type(exc).__name__}: {exc}"[:500]
            raise
        finally:
            parent_step_var.reset(token)
            latency_ms = (time.perf_counter() - started) * 1000
            self._emit(step, parent, latency_ms)

    def record(
        self,
        kind: TraceKind,
        *,
        agent: str | None = None,
        tool: str | None = None,
        input: Any = None,
        output: Any = None,
        latency_ms: float = 0.0,
        error: str | None = None,
        **extra: Any,
    ) -> str:
        step = Step(kind, agent or self.agent, tool, input, extra.pop("model", None))
        step.step_id = new_step_id(self.service)
        step.output = output
        step.error = error
        for key, value in extra.items():
            setattr(step, key, value)
        self._emit(step, parent_step_var.get(), latency_ms)
        return step.step_id

    def _emit(self, step: Step, parent: str | None, latency_ms: float) -> None:
        AGENT_LATENCY.observe(latency_ms / 1000, agent=step.agent, kind=step.kind)
        if step.cost_usd:
            LLM_COST.inc(step.cost_usd, agent=step.agent)
        if step.tokens_in or step.tokens_out:
            LLM_TOKENS.inc(step.tokens_in + step.tokens_out, agent=step.agent)
        record = TraceRecord(
            run_id=run_id_var.get() or "-",
            step_id=step.step_id,
            parent_step=parent,
            service=self.service,
            agent=step.agent,
            kind=step.kind,
            tool=step.tool,
            input=clip(step.input, self.clip_chars),
            output=clip(step.output, self.clip_chars),
            tokens_in=step.tokens_in,
            tokens_out=step.tokens_out,
            cost_usd=round(step.cost_usd, 6),
            latency_ms=round(latency_ms, 2),
            retries=step.retries,
            model=step.model,
            cache_hit=step.cache_hit,
            error=step.error,
        )
        SINK.emit(record)
