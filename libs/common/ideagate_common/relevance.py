"""Relevance floors for retrieved evidence (config/features.yaml, measured on real queries)."""

from __future__ import annotations

from .configfiles import load_yaml


def _kind(reranker: str) -> str:
    return "cross_encoder" if reranker.startswith("ms-marco") else "lexical"


def relevance_floor(reranker: str) -> float:
    return float(load_yaml("features.yaml")["retrieval"]["relevance_floor"][_kind(reranker)])


def competitor_floor(reranker: str) -> float:
    return float(load_yaml("features.yaml")["retrieval"]["competitor_floor"][_kind(reranker)])
