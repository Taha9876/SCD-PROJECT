"""Scoring backends in fallback order: fine-tuned -> hosted -> rubric engine.

Every model output is validated against the score schema: valid JSON, score
0-5 (or null to abstain), confidence 0-1, evidence ids that exist in the
given evidence. Invalid output is retried once, then the next backend is
used and the fallback is logged and counted.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from ideagate_common import settings
from ideagate_common.configfiles import load_rubric
from ideagate_common.llm import LLMClient, LLMUnavailable, parse_json_reply
from ideagate_common.metrics import REGISTRY
from ideagate_common.schemas import DimensionScore, ScoreRequest
from ideagate_common.tracing import Tracer

from .prompting import full_messages, short_messages
from .rubric_engine import ENGINE_MODEL, round_half, score_with_engine

tracer = Tracer("scorer")
FALLBACKS = REGISTRY.counter("ideagate_scorer_fallbacks_total", "Scorer fallbacks by from/to backend and reason")
INVALID = REGISTRY.counter("ideagate_scorer_invalid_outputs_total", "Invalid model outputs by backend")
GUARD_BAND = 1.5


class InvalidOutput(ValueError):
    pass


class BackendUnavailable(RuntimeError):
    pass


@dataclass
class Raw:
    text: str
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0


def validate(text: str, req: ScoreRequest) -> dict[str, Any]:
    try:
        data = parse_json_reply(text)
    except (ValueError, json.JSONDecodeError) as exc:
        raise InvalidOutput("not JSON") from exc
    if not isinstance(data, dict):
        raise InvalidOutput("not a JSON object")
    known = {e.evidence_id for e in req.evidence}
    ids = data.get("evidence_ids") or []
    if not isinstance(ids, list) or any(not isinstance(i, str) for i in ids):
        raise InvalidOutput("evidence_ids must be a list of strings")
    unknown = [i for i in ids if i not in known]
    if unknown:
        raise InvalidOutput(f"unknown evidence ids {unknown[:3]}")
    score = data.get("score")
    if score is not None:
        if not isinstance(score, int | float) or not 0 <= float(score) <= 5:
            raise InvalidOutput("score must be 0-5 or null")
        if not ids:
            raise InvalidOutput("a score must cite evidence ids")
    conf = data.get("confidence", 0.5)
    if not isinstance(conf, int | float) or not 0 <= float(conf) <= 1:
        raise InvalidOutput("confidence must be 0-1")
    reason = str(data.get("reason", ""))[:600]
    # Ids quoted inside the reason must be real too: the fine-tuned model once cited
    # an id in its reason that was not in the evidence (eval/results/finetune_comparison.json).
    invented = [i for i in re.findall(r"\[(card_[0-9a-f]+#c\d+)\]", reason) if i not in known]
    if invented:
        raise InvalidOutput(f"reason cites unknown evidence ids {invented[:3]}")
    return {"score": None if score is None else round_half(float(score)), "confidence": float(conf),
            "evidence_ids": ids, "reason": reason}


class Backend(Protocol):
    name: str

    @property
    def configured(self) -> bool: ...

    async def call(self, req: ScoreRequest) -> Raw: ...


class FineTunedBackend:
    """The LoRA-tuned 1-3B model behind an OpenAI-compatible server (llama.cpp) inside the cluster."""

    name = "finetuned"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.transport = transport

    @property
    def configured(self) -> bool:
        return bool(settings.env("FT_MODEL_URL"))

    async def call(self, req: ScoreRequest) -> Raw:
        url = settings.env("FT_MODEL_URL")
        if not url:
            raise BackendUnavailable("FT_MODEL_URL not set")
        model = settings.env("FT_MODEL_NAME", "scorer-lora@v1") or "scorer-lora@v1"
        try:
            async with httpx.AsyncClient(transport=self.transport, timeout=60) as client:
                resp = await client.post(f"{url.rstrip('/')}/chat/completions", json={
                    "model": model, "messages": short_messages(req), "temperature": 0.0, "max_tokens": 220,
                })
        except httpx.HTTPError as exc:
            raise BackendUnavailable(f"model server unreachable: {type(exc).__name__}") from exc
        if resp.status_code >= 400:
            raise BackendUnavailable(f"model server returned {resp.status_code}")
        body = resp.json()
        usage = body.get("usage", {})
        return Raw(body["choices"][0]["message"]["content"] or "", model,
                   int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0)), 0.0)


class HostedBackend:
    name = "hosted"

    def __init__(self) -> None:
        self.client = LLMClient("scorer", service="scorer")

    @property
    def configured(self) -> bool:
        return self.client.available

    async def call(self, req: ScoreRequest) -> Raw:
        messages, _ = full_messages(req)
        try:
            result = await self.client.chat(messages, max_tokens=260, temperature=0.0)
        except LLMUnavailable as exc:
            raise BackendUnavailable(str(exc)) from exc
        return Raw(result.text, result.model or "hosted", result.tokens_in, result.tokens_out, result.cost_usd)


class Scorer:
    def __init__(self, finetuned: FineTunedBackend | None = None, hosted: HostedBackend | None = None) -> None:
        self.backends: list[Backend] = [finetuned or FineTunedBackend(), hosted or HostedBackend()]

    async def score(self, req: ScoreRequest) -> DimensionScore:
        engine = score_with_engine(req)
        if engine.abstained or req.engine_only:
            tracer.record("agent_step", agent=f"scorer_{req.dimension.value}", tool="rubric-engine",
                          input={"evidence": len(req.evidence)},
                          output={"score": engine.score, "abstained": engine.abstained}, model=ENGINE_MODEL)
            return engine
        rubric_id = load_rubric(req.dimension.value)["id"]
        for backend in self.backends:
            if not backend.configured:
                continue
            for attempt in (1, 2):
                async with tracer.step("llm_call", agent=f"scorer_{req.dimension.value}", tool=backend.name,
                                       input={"dimension": req.dimension.value, "attempt": attempt}) as step:
                    started = time.perf_counter()
                    try:
                        raw = await backend.call(req)
                        step.model, step.tokens_in, step.tokens_out = raw.model, raw.tokens_in, raw.tokens_out
                        step.cost_usd, step.retries = raw.cost_usd, attempt - 1
                        parsed = validate(raw.text, req)
                    except InvalidOutput as exc:
                        INVALID.inc(backend=backend.name)
                        step.error = f"invalid output: {exc}"
                        if attempt == 1:
                            continue
                        FALLBACKS.inc(**{"from": backend.name, "reason": "invalid"})
                        break
                    except BackendUnavailable as exc:
                        step.error = str(exc)
                        FALLBACKS.inc(**{"from": backend.name, "reason": "unavailable"})
                        break
                    step.output = parsed
                return self._merge(req, engine, parsed, raw.model, rubric_id, backend.name,
                                   (time.perf_counter() - started) * 1000)
        tracer.record("agent_step", agent=f"scorer_{req.dimension.value}", tool="rubric-engine",
                      input={"evidence": len(req.evidence)}, output={"score": engine.score}, model=ENGINE_MODEL)
        return engine

    @staticmethod
    def _merge(req: ScoreRequest, engine: DimensionScore, parsed: dict[str, Any], model: str, rubric_id: str,
               backend: str, latency_ms: float) -> DimensionScore:
        if parsed["score"] is None:
            return DimensionScore(dimension=req.dimension, score=None, confidence=0.0, abstained=True,
                                  reason=parsed["reason"] or "Model abstained.", rubric_version=rubric_id,
                                  model=model, features=req.features)
        model_score = parsed["score"]
        assert engine.score is not None
        # Guard rail: the model may move the computed score by at most 1.5 points.
        final = round_half(min(max(model_score, engine.score - GUARD_BAND), engine.score + GUARD_BAND))
        features = {**engine.features, "engine_score": engine.score, "model_score": model_score,
                    "backend": backend, "latency_ms": round(latency_ms, 1)}
        return DimensionScore(
            dimension=req.dimension, score=final, confidence=round(min(parsed["confidence"], 0.95), 3),
            evidence_ids=parsed["evidence_ids"], features=features, reason=parsed["reason"] or engine.reason,
            rubric_version=rubric_id, model=model,
        )


def engine_only_model() -> str:
    return ENGINE_MODEL
