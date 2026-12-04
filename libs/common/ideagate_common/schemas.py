"""Data contracts shared by all modules (guide Section 2).

Every service validates its inputs and outputs against these models. The JSON
Schema files in ``schemas/`` are exported from here by
``scripts/export_schemas.py`` so the contract is reviewable without Python.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def utcnow() -> datetime:
    return datetime.now(UTC)


class Dimension(StrEnum):
    DEMAND_PAIN = "demand_pain"
    COMPETITION = "competition"
    DIFFERENTIATION = "differentiation"
    FEASIBILITY = "feasibility"
    RISK = "risk"
    LEARNING = "learning"


DIMENSIONS: list[Dimension] = list(Dimension)
# The floor applies to the first five dimensions only (description 5.3).
FLOOR_DIMENSIONS: list[Dimension] = DIMENSIONS[:5]


class VerdictLabel(StrEnum):
    GO = "GO"
    PIVOT = "PIVOT"
    NO_GO = "NO-GO"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class Stability(StrEnum):
    STABLE = "STABLE"
    BORDERLINE = "BORDERLINE"


class Goal(StrEnum):
    STARTUP = "startup"
    PORTFOLIO = "portfolio"
    COURSE_PROJECT = "course_project"


class Compute(StrEnum):
    LAPTOP = "laptop"
    FREE_GPU = "free_gpu"
    PAID = "paid"


class CardKind(StrEnum):
    PRODUCT = "product"  # a launched company or product (YC, Show HN)
    REPO = "repo"  # an open-source project (GitHub)
    COMPLAINT = "complaint"  # a stated problem or request (Ask HN, issues)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Loose(BaseModel):
    model_config = ConfigDict(extra="ignore")


# --------------------------------------------------------------------------
# 2.1 Idea card and student profile
# --------------------------------------------------------------------------


class CardSourceRef(Loose):
    platform: str
    url: str
    fetched_at: datetime | None = None


class IdeaCard(Loose):
    id: str
    name: str
    summary: str = ""
    problem: str = ""
    customer: str = ""
    niche_tags: list[str] = Field(default_factory=list)
    stage: str = "unknown"
    funding_usd: float | None = None
    kind: CardKind = CardKind.PRODUCT
    source: str
    url: str
    published_at: datetime | None = None
    fetched_at: datetime | None = None
    text: str = ""
    signals: dict[str, float] = Field(default_factory=dict)
    sources: list[CardSourceRef] = Field(default_factory=list)


class StudentProfile(Loose):
    user_id: str = ""
    skills: list[str] = Field(default_factory=list)
    hours_per_week: float = Field(default=10, ge=0, le=100)
    weeks_available: float = Field(default=12, ge=0, le=104)
    team_size: int = Field(default=1, ge=1, le=10)
    compute: Compute = Compute.LAPTOP
    goal: Goal = Goal.PORTFOLIO
    interests: list[str] = Field(default_factory=list)
    learning_goals: list[str] = Field(default_factory=list)
    version: int = 1

    @field_validator("skills", "interests", "learning_goals")
    @classmethod
    def _clean_list(cls, value: list[str]) -> list[str]:
        seen: list[str] = []
        for item in value:
            item = item.strip().lower()[:40]
            if item and item not in seen:
                seen.append(item)
        return seen[:30]

    @property
    def available_hours(self) -> float:
        return self.hours_per_week * self.weeks_available * self.team_size


class Idea(Loose):
    id: str | None = None
    version: int = 1
    title: str = Field(min_length=3, max_length=140)
    one_liner: str = Field(default="", max_length=400)
    problem: str = Field(default="", max_length=1500)
    customer: str = Field(default="", max_length=200)
    core_features: list[str] = Field(default_factory=list)
    niche: str | None = None
    assumptions: dict[str, str] = Field(default_factory=dict)
    gap_evidence_ids: list[str] = Field(default_factory=list)
    source: Literal["own", "generated"] = "own"

    def as_text(self) -> str:
        parts = [self.title, self.one_liner, self.problem]
        if self.customer:
            parts.append(f"For: {self.customer}")
        if self.core_features:
            parts.append("Features: " + "; ".join(self.core_features))
        return ". ".join(p.strip().rstrip(".") for p in parts if p and p.strip())


# --------------------------------------------------------------------------
# 2.2 Evidence item and dimension score
# --------------------------------------------------------------------------


class EvidenceItem(Loose):
    evidence_id: str
    card_id: str
    quote: str
    source: str
    url: str = ""
    retrieved_at: datetime = Field(default_factory=utcnow)
    card_name: str = ""
    kind: CardKind = CardKind.PRODUCT
    published_at: datetime | None = None
    score: float = 0.0
    flags: list[str] = Field(default_factory=list)
    signals: dict[str, float] = Field(default_factory=dict)


class ScoreAdjustment(Loose):
    reason: str
    delta_score: float
    delta_confidence: float
    objection_id: str | None = None


class DimensionScore(Loose):
    dimension: Dimension
    score: float | None = Field(default=None, ge=0, le=5)
    confidence: float = Field(default=0.0, ge=0, le=1)
    evidence_ids: list[str] = Field(default_factory=list)
    features: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""
    rubric_version: str = ""
    model: str = ""
    abstained: bool = False
    adjustments: list[ScoreAdjustment] = Field(default_factory=list)


# --------------------------------------------------------------------------
# 2.3 Verdict and trace record
# --------------------------------------------------------------------------


GateStatus = Literal["pass", "fail", "skipped"]


class GateInputs(Loose):
    n_sources: int = 0
    n_platforms: int = 0
    est_effort_hours: float = 0.0
    available_hours: float = 0.0
    risk_blockers: list[str] = Field(default_factory=list)
    duplicate_of: str | None = None
    duplicate_similarity: float = 0.0


class WhatIfChange(Loose):
    change: str
    dimension: Dimension | None = None
    from_score: float | None = None
    to_score: float | None = None
    new_score: float
    new_verdict: VerdictLabel
    stable: bool = False


class SensitivityFlip(Loose):
    perturbation: str
    score: float
    verdict: VerdictLabel


class Sensitivity(Loose):
    runs: int = 0
    flipped: int = 0
    flips: list[SensitivityFlip] = Field(default_factory=list)


class Verdict(Loose):
    idea_id: str | None = None
    version: int = 1
    run_id: str | None = None
    verdict: VerdictLabel
    stability: Stability = Stability.STABLE
    score: float | None = None
    confidence: float = 0.0
    gates: dict[str, GateStatus] = Field(default_factory=dict)
    gate_notes: dict[str, str] = Field(default_factory=dict)
    weights: dict[str, float] = Field(default_factory=dict)
    thresholds: dict[str, float] = Field(default_factory=dict)
    scores: list[DimensionScore] = Field(default_factory=list)
    weakest_dimension: Dimension | None = None
    what_would_make_go: list[WhatIfChange] = Field(default_factory=list)
    sensitivity: Sensitivity = Field(default_factory=Sensitivity)
    reasons: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    versions: dict[str, str] = Field(default_factory=dict)
    # Inputs kept with the verdict so a challenge can recompute it later.
    gate_inputs: GateInputs | None = None
    profile: StudentProfile | None = None


TraceKind = Literal["tool_call", "llm_call", "decision", "agent_step", "event"]


class TraceRecord(Loose):
    run_id: str
    step_id: str
    parent_step: str | None = None
    service: str = ""
    agent: str
    kind: TraceKind
    tool: str | None = None
    input: Any = None
    output: Any = None
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    latency_ms: float = 0.0
    retries: int = 0
    model: str | None = None
    cache_hit: bool = False
    error: str | None = None
    ts: datetime = Field(default_factory=utcnow)


# --------------------------------------------------------------------------
# Internal endpoint payloads (guide Section 3)
# --------------------------------------------------------------------------


class FetchRequest(Strict):
    url: str = Field(min_length=8, max_length=2000)
    format: Literal["json", "text"] = "json"
    purpose: str = Field(default="scout", max_length=60)
    max_bytes: int = Field(default=5_000_000, ge=1_000, le=20_000_000)


class FetchResponse(Loose):
    url: str
    status: int
    content: Any = None
    from_cache: bool = False
    sanitized_segments: int = 0
    fetched_at: datetime = Field(default_factory=utcnow)


class SearchFilters(Loose):
    since: datetime | None = None
    until: datetime | None = None
    sources: list[str] = Field(default_factory=list)
    niches: list[str] = Field(default_factory=list)
    kinds: list[CardKind] = Field(default_factory=list)
    exclude_card_ids: list[str] = Field(default_factory=list)


class SearchRequest(Loose):
    query: str = Field(min_length=2, max_length=1000)
    top_k: int = Field(default=8, ge=1, le=50)
    filters: SearchFilters = Field(default_factory=SearchFilters)
    mode: Literal["hybrid", "vector", "keyword"] = "hybrid"
    rerank: bool = True


class SearchResponse(Loose):
    query: str
    items: list[EvidenceItem]
    mode: str
    reranker: str
    index_version: str
    cache_hit: bool = False


class ScoreRequest(Loose):
    dimension: Dimension
    rubric_version: str | None = None
    idea: Idea
    profile: StudentProfile | None = None
    evidence: list[EvidenceItem] = Field(default_factory=list)
    features: dict[str, Any] = Field(default_factory=dict)
    engine_only: bool = False  # skip model backends (cheap previews, label drafts)


class VerdictRequest(Loose):
    idea_id: str | None = None
    version: int = 1
    run_id: str | None = None
    scores: list[DimensionScore]
    profile: StudentProfile
    gate_inputs: GateInputs
    weights: dict[str, float] | None = None


class Claim(Loose):
    claim_id: str
    text: str = Field(min_length=3, max_length=2000)
    evidence_ids: list[str] = Field(default_factory=list)
    dimension: Dimension | None = None


class ClaimCheck(Loose):
    claim_id: str
    supported: bool
    support: float
    reason: str
    supporting_ids: list[str] = Field(default_factory=list)
    flagged_ids: list[str] = Field(default_factory=list)


class Objection(Loose):
    objection_id: str
    idea_title: str = ""
    dimension: Dimension
    text: str
    evidence_ids: list[str] = Field(default_factory=list)
    severity: Literal["minor", "major", "fatal"] = "major"
    accepted: bool | None = None
