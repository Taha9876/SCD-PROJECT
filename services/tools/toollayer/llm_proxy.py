"""Model calls leave the cluster here, like every other outbound request.

Supports any OpenAI-compatible chat API (OpenAI, Groq, OpenRouter, Gemini's
compatible endpoint, Ollama) and the Anthropic Messages API. Keys live only
in this pod (``llm-keys`` Secret). Every call is priced and counted against
the run's hard cap from ``config/budgets.yaml``.
"""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, Field

from ideagate_common import settings
from ideagate_common.configfiles import load_yaml
from ideagate_common.metrics import REGISTRY

from .policy import PolicyError, load_policy

LLM_CALLS = REGISTRY.counter("ideagate_llm_proxy_calls_total", "Model calls through M5 by provider and outcome")


class ChatRequest(BaseModel):
    agent: str = Field(max_length=60)
    messages: list[dict[str, str]] = Field(min_length=1, max_length=40)
    max_tokens: int = Field(default=700, ge=16, le=4000)
    temperature: float = Field(default=0.2, ge=0, le=1.5)
    json_mode: bool = True
    model: str | None = None


def price(model: str, tokens_in: int, tokens_out: int) -> float:
    pricing = load_yaml("budgets.yaml").get("pricing", {})
    key = next((k for k in pricing if k != "default" and k in model), "default")
    rate_in, rate_out = pricing.get(key, pricing.get("default", [0.15, 0.6]))
    return (tokens_in * rate_in + tokens_out * rate_out) / 1_000_000


class RunSpend:
    def __init__(self) -> None:
        self.by_run: dict[str, float] = {}

    def check(self, run_id: str | None) -> None:
        if not run_id:
            return
        cap = float(load_yaml("budgets.yaml").get("run", {}).get("hard_cost_usd", 0.2))
        if self.by_run.get(run_id, 0.0) >= cap:
            raise PolicyError(402, f"run {run_id} reached the hard spend cap of ${cap:.2f}")

    def add(self, run_id: str | None, cost: float) -> None:
        if run_id:
            self.by_run[run_id] = self.by_run.get(run_id, 0.0) + cost


async def chat(req: ChatRequest, run_id: str | None, spend: RunSpend, transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    provider = (settings.env("LLM_PROVIDER", "offline") or "offline").lower()
    if provider == "offline":
        raise PolicyError(503, "no model provider configured (LLM_PROVIDER=offline)")
    spend.check(run_id)
    model = req.model or settings.env("LLM_MODEL") or ("claude-haiku-4-5" if provider == "anthropic" else "gpt-4o-mini")
    key = settings.env("LLM_API_KEY", "") or ""
    if provider == "anthropic":
        base = settings.env("LLM_BASE_URL", "https://api.anthropic.com") or ""
    else:
        base = settings.env("LLM_BASE_URL", "https://api.openai.com/v1") or ""
    host = (urlsplit(base).hostname or "").lower()
    allowed = set(load_policy().get("llm_hosts", []))
    is_local = host in {"ollama", "model-server", "llama-cpp"} or host.endswith(".svc.cluster.local")
    if host not in allowed and not is_local:
        raise PolicyError(403, f"model host {host!r} is not on the allow-list")

    started = time.perf_counter()
    async with httpx.AsyncClient(transport=transport, timeout=60) as client:
        if provider == "anthropic":
            system = "\n".join(m["content"] for m in req.messages if m["role"] == "system")
            msgs = [m for m in req.messages if m["role"] != "system"]
            resp = await client.post(
                f"{base.rstrip('/')}/v1/messages",
                headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                json={"model": model, "max_tokens": req.max_tokens, "temperature": req.temperature,
                      "system": system, "messages": msgs},
            )
            if resp.status_code >= 400:
                LLM_CALLS.inc(provider=provider, outcome=str(resp.status_code))
                raise PolicyError(502, f"model provider returned {resp.status_code}")
            body = resp.json()
            text = "".join(block.get("text", "") for block in body.get("content", []))
            tokens_in = int(body.get("usage", {}).get("input_tokens", 0))
            tokens_out = int(body.get("usage", {}).get("output_tokens", 0))
        else:
            payload: dict[str, Any] = {"model": model, "messages": req.messages,
                                       "max_tokens": req.max_tokens, "temperature": req.temperature}
            if req.json_mode:
                payload["response_format"] = {"type": "json_object"}
            headers = {"Authorization": f"Bearer {key}"} if key else {}
            resp = await client.post(f"{base.rstrip('/')}/chat/completions", headers=headers, json=payload)
            if resp.status_code >= 400:
                LLM_CALLS.inc(provider=provider, outcome=str(resp.status_code))
                raise PolicyError(502, f"model provider returned {resp.status_code}")
            body = resp.json()
            text = body["choices"][0]["message"]["content"] or ""
            tokens_in = int(body.get("usage", {}).get("prompt_tokens", 0))
            tokens_out = int(body.get("usage", {}).get("completion_tokens", 0))
    cost = price(model, tokens_in, tokens_out)
    spend.add(run_id, cost)
    LLM_CALLS.inc(provider=provider, outcome="ok")
    return {
        "text": text, "tokens_in": tokens_in, "tokens_out": tokens_out, "cost_usd": round(cost, 7),
        "model": model, "provider": provider, "latency_ms": round((time.perf_counter() - started) * 1000, 1),
    }
