"""Run runtime: state machine, budgets, events, pauses for the user, step cache.

A workflow is a list of named states. The runtime moves through them, emits
an event for every state, tool call and decision (the live view in M1 is
built from these), traces every decision to M13, enforces the run budget, and
pauses when the user must answer a question or approve an expensive step.
Step outputs are cached by their inputs, so re-running after a change only
re-runs the steps whose inputs changed.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from ideagate_common.configfiles import load_yaml
from ideagate_common.context import run_id_var, user_id_var
from ideagate_common.http import ServiceClient, ServiceError
from ideagate_common.metrics import REGISTRY
from ideagate_common.tracing import Tracer

RUNS = REGISTRY.counter("ideagate_runs_total", "Runs by kind and final status")
STEP_SECONDS = REGISTRY.histogram("ideagate_orchestrator_state_seconds", "Time per workflow state")
APPROVALS = REGISTRY.counter("ideagate_approvals_total", "Approval prompts by decision")


class BudgetExceeded(Exception):
    pass


class Declined(Exception):
    pass


class RunCancelled(Exception):
    pass


@dataclass
class Budget:
    max_cost_usd: float
    hard_cost_usd: float
    max_tokens: int
    max_pages: int
    max_steps: int
    spent_usd: float = 0.0
    tokens: int = 0
    pages: int = 0
    steps: int = 0
    extra_usd: float = 0.0  # raised when the user approves going over

    @classmethod
    def from_config(cls) -> Budget:
        r = load_yaml("budgets.yaml")["run"]
        return cls(float(r["max_cost_usd"]), float(r["hard_cost_usd"]), int(r["max_tokens"]),
                   int(r["max_pages"]), int(r["max_steps"]))

    @property
    def limit_usd(self) -> float:
        return self.max_cost_usd + self.extra_usd

    def charge(self, usd: float = 0.0, tokens: int = 0, pages: int = 0, steps: int = 1) -> None:
        self.spent_usd += usd
        self.tokens += tokens
        self.pages += pages
        self.steps += steps
        if self.spent_usd > self.hard_cost_usd:
            raise BudgetExceeded(f"hard cap ${self.hard_cost_usd:.2f} reached")
        if self.steps > self.max_steps:
            raise BudgetExceeded(f"step cap {self.max_steps} reached")
        if self.tokens > self.max_tokens:
            raise BudgetExceeded(f"token cap {self.max_tokens} reached")

    def as_dict(self) -> dict[str, Any]:
        return {"spent_usd": round(self.spent_usd, 5), "limit_usd": round(self.limit_usd, 5),
                "tokens": self.tokens, "pages": self.pages, "steps": self.steps,
                "max_pages": self.max_pages, "max_steps": self.max_steps}


@dataclass
class Pending:
    kind: str  # "question" | "approval"
    payload: dict[str, Any]
    future: asyncio.Future[Any]


@dataclass
class Run:
    id: str
    kind: str
    user_id: str
    input: dict[str, Any]
    status: str = "queued"
    state: str = "queued"
    events: list[dict[str, Any]] = field(default_factory=list)
    result: dict[str, Any] | None = None
    error: str | None = None
    budget: Budget = field(default_factory=Budget.from_config)
    pending: Pending | None = None
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    started: float = field(default_factory=time.perf_counter)
    subscribers: list[asyncio.Queue[dict[str, Any] | None]] = field(default_factory=list)
    step_cache: dict[str, Any] = field(default_factory=dict)
    replay: dict[str, list[Any]] | None = None
    task: asyncio.Task[Any] | None = None

    def public(self) -> dict[str, Any]:
        return {
            "run_id": self.id, "kind": self.kind, "status": self.status, "state": self.state,
            "budget": self.budget.as_dict(), "result": self.result, "error": self.error,
            "pending": None if self.pending is None else {"kind": self.pending.kind, **self.pending.payload},
            "created_at": self.created_at, "events": len(self.events),
        }


class Registry:
    def __init__(self) -> None:
        self.runs: dict[str, Run] = {}

    def new(self, kind: str, user_id: str, body: dict[str, Any]) -> Run:
        run = Run(id=f"run_{uuid.uuid4().hex[:10]}", kind=kind, user_id=user_id, input=body)
        self.runs[run.id] = run
        if len(self.runs) > 500:  # keep memory bounded; finished runs live on in M2 and M13
            for old in [r for r in self.runs.values() if r.status in {"done", "failed"}][:100]:
                self.runs.pop(old.id, None)
        return run

    def get(self, run_id: str) -> Run | None:
        return self.runs.get(run_id)


REGISTRY_RUNS = Registry()


class Ctx:
    """What a workflow step sees: emit events, call modules, pause, cache, trace."""

    def __init__(self, run: Run) -> None:
        self.run = run
        self.tracer = Tracer("orchestrator", "supervisor", clip_chars=400_000)
        self._replay_pos: dict[str, int] = {}

    # ------------------------------------------------------------ events

    def emit(self, type_: str, **data: Any) -> None:
        event = {"seq": len(self.run.events) + 1, "ts": datetime.now(UTC).isoformat(), "type": type_,
                 "state": self.run.state, "spend": self.run.budget.as_dict(), **data}
        self.run.events.append(event)
        for q in list(self.run.subscribers):
            q.put_nowait(event)

    def decision(self, name: str, detail: Any) -> None:
        self.tracer.record("decision", agent="supervisor", tool=name, input=None, output=detail)
        self.emit("decision", name=name, detail=detail)

    # ------------------------------------------------------------ module calls

    async def call(self, service: str, method: str, path: str, body: Any = None, *, agent: str,
                   timeout: float = 60, retries: int = 1, est_usd: float = 0.0) -> Any:
        """Call another module as a traced tool call, with timeout, retries and budget accounting."""
        tool = f"{service}{path}"
        if self.run.replay is not None:
            return self._replayed(tool)
        self.emit("tool_call", agent=agent, tool=tool, status="started")
        client = ServiceClient(service, timeout=timeout, retries=retries)
        async with self.tracer.step("tool_call", agent=agent, tool=tool, input=body) as step:
            try:
                out = await asyncio.wait_for(client.request(method, path, json=body), timeout=timeout + 5)
            except TimeoutError as exc:
                step.error = "timeout"
                self.emit("tool_call", agent=agent, tool=tool, status="timeout")
                raise ServiceError(service, 504, "timed out") from exc
            except ServiceError as exc:
                self.emit("tool_call", agent=agent, tool=tool, status="error", detail=str(exc.detail)[:200])
                raise
            step.retries = client.last_retries
            step.output = out
            cost = _cost_of(out) + est_usd
            step.cost_usd = cost
            self.run.budget.charge(usd=cost, tokens=_tokens_of(out), pages=_pages_of(out))
        self.emit("tool_call", agent=agent, tool=tool, status="done", cost_usd=round(cost, 6))
        return out

    def _replayed(self, tool: str) -> Any:
        assert self.run.replay is not None
        pos = self._replay_pos.get(tool, 0)
        outputs = self.run.replay.get(tool, [])
        if pos >= len(outputs):
            raise ServiceError(tool, 404, "no recorded output left for this call in the replayed run")
        self._replay_pos[tool] = pos + 1
        self.emit("tool_call", agent="replay", tool=tool, status="replayed")
        return outputs[pos]

    # ------------------------------------------------------------ step cache (re-run only what changed)

    async def cached(self, name: str, inputs: Any, fn: Callable[[], Awaitable[Any]]) -> Any:
        key = name + ":" + hashlib.sha256(json.dumps(inputs, sort_keys=True, default=str).encode()).hexdigest()[:16]
        if key in self.run.step_cache:
            self.emit("cache", step=name, hit=True)
            return self.run.step_cache[key]
        out = await fn()
        self.run.step_cache[key] = out
        return out

    # ------------------------------------------------------------ pausing for the user

    async def ask(self, kind: str, payload: dict[str, Any], timeout: float = 900) -> Any:
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Any] = loop.create_future()
        self.run.pending = Pending(kind, payload, fut)
        previous = self.run.status
        self.run.status = "awaiting_answer" if kind == "question" else "awaiting_approval"
        self.emit("pause", kind=kind, **payload)
        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self.run.pending = None
            self.run.status = previous

    async def approve_spend(self, action: str, estimate_usd: float, detail: str) -> bool:
        """Stop and ask before going over budget (U4). Returns True when the step may run."""
        check = await self.call("critic", "POST", "/approval/check", {
            "spent_usd": self.run.budget.spent_usd, "estimate_usd": estimate_usd,
            "budget_usd": self.run.budget.limit_usd}, agent="approval_gate", retries=0)
        if not check["needs_approval"]:
            return True
        self.decision("ask_approval", {"action": action, "estimate_usd": estimate_usd, "reason": check["reason"]})
        answer = await self.ask("approval", {"action": action, "estimate_usd": round(estimate_usd, 4),
                                             "reason": check["reason"], "detail": detail})
        approved = bool(answer)
        APPROVALS.inc(decision="approved" if approved else "declined")
        if approved:
            self.run.budget.extra_usd += estimate_usd
        await self.safe_call("profile", "POST", f"/runs/{self.run.id}/approvals",
                             {"action": action, "decision": "approved" if approved else "declined",
                              "estimate_usd": estimate_usd}, agent="supervisor")
        self.decision("approval", {"action": action, "approved": approved})
        return approved

    async def safe_call(self, service: str, method: str, path: str, body: Any = None, *, agent: str) -> Any:
        try:
            return await self.call(service, method, path, body, agent=agent, retries=1)
        except ServiceError:
            return None


def _cost_of(out: Any) -> float:
    if isinstance(out, dict):
        return float(out.get("cost_usd", 0.0) or 0.0)
    return 0.0


def _tokens_of(out: Any) -> int:
    if isinstance(out, dict):
        return int(out.get("tokens_in", 0) or 0) + int(out.get("tokens_out", 0) or 0)
    return 0


def _pages_of(out: Any) -> int:
    if isinstance(out, dict):
        return int(out.get("pages", 0) or 0)
    return 0


Workflow = Callable[[Ctx], Awaitable[dict[str, Any]]]


async def execute(run: Run, workflow: Workflow) -> None:
    ctx = Ctx(run)
    token_run = run_id_var.set(run.id)
    token_user = user_id_var.set(run.user_id)
    run.status = "running"
    ctx.emit("run", status="started", kind=run.kind)
    await ctx.safe_call("profile", "PUT", f"/runs/{run.id}", {"user_id": run.user_id, "kind": run.kind,
                                                               "status": "running"}, agent="supervisor")
    if run.replay is None:  # M13 keeps the input so the run can be replayed later
        await ctx.safe_call("agentops", "PUT", f"/runs/{run.id}/meta", {"kind": run.kind, "input": run.input,
                                                                         "user_id": run.user_id}, agent="supervisor")
    try:
        run.result = await workflow(ctx)
        run.status = "done"
    except Declined as exc:
        run.status, run.error = "done", f"declined: {exc}"
    except BudgetExceeded as exc:
        run.status, run.error = "failed", f"budget: {exc}"
    except (ServiceError, TimeoutError, RunCancelled) as exc:
        run.status, run.error = "failed", str(exc)[:500]
    except Exception as exc:  # noqa: BLE001 - a run must always end with a status
        run.status, run.error = "failed", f"{type(exc).__name__}: {exc}"[:500]
    finally:
        run.state = "finished"
        elapsed = time.perf_counter() - run.started
        RUNS.inc(kind=run.kind, status=run.status)
        ctx.emit("run", status=run.status, error=run.error, seconds=round(elapsed, 2))
        await ctx.safe_call("profile", "PUT", f"/runs/{run.id}", {
            "status": run.status, "cost_usd": run.budget.spent_usd,
            "summary": {"error": run.error, "steps": run.budget.steps, "seconds": round(elapsed, 2)},
        }, agent="supervisor")
        await ctx.safe_call("profile", "PUT", f"/traces-index/{run.id}", {
            "cost": run.budget.spent_usd, "latency": round(elapsed * 1000, 1), "status": run.status,
            "steps": run.budget.steps}, agent="supervisor")
        for q in list(run.subscribers):
            q.put_nowait(None)
        run_id_var.reset(token_run)
        user_id_var.reset(token_user)


class StateMachine:
    """Named states with explicit transitions; every transition is an event and a traced decision."""

    def __init__(self, ctx: Ctx, name: str, states: list[str]) -> None:
        self.ctx = ctx
        self.name = name
        self.states = states
        self.index = -1
        self._entered = 0.0

    def enter(self, state: str) -> None:
        if state not in self.states:
            raise ValueError(f"{self.name}: unknown state {state}")
        now = time.perf_counter()
        if self.index >= 0 and self._entered:
            STEP_SECONDS.observe(now - self._entered, workflow=self.name, state=self.states[self.index])
        self.index = self.states.index(state)
        self._entered = now
        self.ctx.run.state = state
        self.ctx.emit("state", workflow=self.name, state=state, step=self.index + 1, of=len(self.states))
        self.ctx.tracer.record("decision", agent="supervisor", tool="transition", output={"workflow": self.name, "to": state})
