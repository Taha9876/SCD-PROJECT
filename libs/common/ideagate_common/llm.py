"""Language-model access for agents and the scorer.

All model calls leave the cluster through M5 (``POST /llm/chat``), the single
controlled exit, which holds the provider keys and enforces per-run budgets.
``LLM_PROVIDER=offline`` (the default) means no model: each agent then uses
its deterministic fallback, so the whole system runs with no key at all.

Cassettes: with ``LLM_CASSETTE_DIR`` set and ``LLM_CASSETTE_MODE=replay``,
responses are served from recorded files keyed by agent and prompt. Behaviour
tests use this to exercise agent logic quickly, for free and without a model.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from . import settings
from .http import ServiceClient, ServiceError
from .tracing import Tracer


@dataclass
class LLMResult:
    text: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    model: str = ""
    provider: str = ""
    latency_ms: float = 0.0
    from_cassette: bool = False


class LLMUnavailable(RuntimeError):
    pass


def provider() -> str:
    return (settings.env("LLM_PROVIDER", "offline") or "offline").lower()


def _cassette_key(agent: str, messages: list[dict[str, str]]) -> str:
    blob = json.dumps({"agent": agent, "messages": messages}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:24]


class LLMClient:
    def __init__(self, agent: str, *, service: str = "agent") -> None:
        self.agent = agent
        self.tracer = Tracer(service, agent)

    @property
    def available(self) -> bool:
        if settings.env("LLM_CASSETTE_MODE") == "replay":
            return True
        return provider() != "offline"

    def _cassette_path(self, key: str) -> Path | None:
        folder = settings.env("LLM_CASSETTE_DIR")
        return Path(folder) / f"{self.agent}-{key}.json" if folder else None

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 700,
        temperature: float = 0.2,
        json_mode: bool = True,
        model: str | None = None,
    ) -> LLMResult:
        key = _cassette_key(self.agent, messages)
        path = self._cassette_path(key)
        mode = settings.env("LLM_CASSETTE_MODE")
        async with self.tracer.step("llm_call", tool="chat", input=messages[-1]["content"][:1500]) as step:
            if mode == "replay":
                if path is None or not path.exists():
                    raise LLMUnavailable(f"no cassette for {self.agent}/{key}")
                result = LLMResult(**json.loads(path.read_text(encoding="utf-8")))
                result.from_cassette = True
            else:
                if provider() == "offline":
                    raise LLMUnavailable("LLM_PROVIDER=offline")
                started = time.perf_counter()
                try:
                    body = await ServiceClient("tools", timeout=60, retries=1).post(
                        "/llm/chat",
                        json={
                            "agent": self.agent,
                            "messages": messages,
                            "max_tokens": max_tokens,
                            "temperature": temperature,
                            "json_mode": json_mode,
                            "model": model,
                        },
                    )
                except ServiceError as exc:
                    raise LLMUnavailable(str(exc)) from exc
                result = LLMResult(
                    text=body["text"],
                    tokens_in=int(body.get("tokens_in", 0)),
                    tokens_out=int(body.get("tokens_out", 0)),
                    cost_usd=float(body.get("cost_usd", 0.0)),
                    model=body.get("model", ""),
                    provider=body.get("provider", provider()),
                    latency_ms=(time.perf_counter() - started) * 1000,
                )
                if mode == "record" and path is not None:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(json.dumps(asdict(result), indent=1), encoding="utf-8")
            step.output = result.text[:1500]
            step.tokens_in, step.tokens_out = result.tokens_in, result.tokens_out
            step.cost_usd, step.model = result.cost_usd, result.model
            step.cache_hit = result.from_cassette
            return result


_JSON_BLOCK = re.compile(r"\{.*\}|\[.*\]", re.S)


def parse_json_reply(text: str) -> Any:
    """Parse a model reply that should be JSON, tolerating code fences and prose around it."""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?|```$", "", text).strip()
    try:
        return json.loads(text)
    except ValueError:
        match = _JSON_BLOCK.search(text)
        if not match:
            raise
        return json.loads(match.group(0))
