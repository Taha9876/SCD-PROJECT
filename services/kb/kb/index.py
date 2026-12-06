"""In-memory hybrid index over the KB chunks.

* Keyword: BM25 (k1 1.2, b 0.75) over stemmed tokens.
* Vector: exact cosine over the chunk embeddings (a few MB; exact search is
  faster than running an ANN service at this size, see decision record 0002).
* Fusion: reciprocal rank fusion (k = 60) of the two candidate lists.
* Rerank: cross-encoder (ms-marco MiniLM) on the fused top 30, or the lexical
  fallback when the model is not present.

Every result keeps its chunk id ("<card id>#c<n>"), which is the evidence id
that scores and claims cite.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ideagate_common.embedder import get_embedder, get_reranker
from ideagate_common.injection import looks_injected
from ideagate_common.kbdb import Card, Chunk, Niche, get_meta
from ideagate_common.schemas import EvidenceItem, SearchFilters
from ideagate_common.text import tokenize, truncate

log = logging.getLogger("kb.index")

RRF_K = 60
CANDIDATES = 100
RERANK_POOL = 20
# At most two model runs at once: each cross-encoder pass allocates its own
# activations, and unbounded concurrency pushed the pod to ~1.9 GB under load.
MODEL_SLOTS = threading.BoundedSemaphore(2)


@dataclass
class Hit:
    idx: int
    score: float


class KBIndex:
    def __init__(self) -> None:
        self.chunk_ids: list[str] = []
        self.card_ids: list[str] = []
        self.texts: list[str] = []
        self.kinds: np.ndarray = np.array([], dtype=object)
        self.sources: np.ndarray = np.array([], dtype=object)
        self.niches: np.ndarray = np.array([], dtype=object)
        self.published: np.ndarray = np.array([], dtype=np.float64)
        self.matrix: np.ndarray = np.zeros((0, 384), dtype=np.float32)
        self.card_meta: dict[str, dict] = {}
        self.niche_names: dict[str, str] = {}
        self.postings: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        self.doc_len: np.ndarray = np.array([], dtype=np.float32)
        self.avgdl = 1.0
        self.version = "empty"
        self.embedder_name = ""
        self.dense_ok = False
        self.loaded_at = 0.0
        self.chunk_pos: dict[str, int] = {}

    @property
    def size(self) -> int:
        return len(self.chunk_ids)

    @classmethod
    def build(cls, session: Session) -> KBIndex:
        started = time.perf_counter()
        idx = cls()
        idx.version = get_meta(session, "index_version", "empty")
        idx.embedder_name = get_meta(session, "embedder", "")
        idx.niche_names = {str(r[0]): str(r[1]) for r in session.execute(select(Niche.id, Niche.name))}
        for card in session.execute(
            select(Card.id, Card.name, Card.url, Card.source, Card.kind, Card.niche_id, Card.published_at,
                   Card.summary, Card.signals, Card.customer)
        ):
            idx.card_meta[card.id] = {
                "name": card.name, "url": card.url, "source": card.source, "kind": card.kind,
                "niche_id": card.niche_id, "published_at": card.published_at, "summary": card.summary,
                "signals": card.signals or {}, "customer": card.customer,
            }
        rows = session.execute(
            select(Chunk.chunk_id, Chunk.card_id, Chunk.text, Chunk.kind, Chunk.source, Chunk.published_at,
                   Chunk.embedding, Chunk.embedder).order_by(Chunk.chunk_id)
        ).all()
        vectors = []
        kinds, sources, niches, published = [], [], [], []
        embedders = set()
        for row in rows:
            idx.chunk_ids.append(row.chunk_id)
            idx.card_ids.append(row.card_id)
            idx.texts.append(row.text)
            kinds.append(row.kind)
            sources.append(row.source)
            niches.append(idx.card_meta.get(row.card_id, {}).get("niche_id") or "")
            ts = row.published_at
            if ts is not None and ts.tzinfo is None:
                ts = ts.replace(tzinfo=UTC)
            published.append(ts.timestamp() if ts else np.nan)
            if row.embedding:
                vectors.append(np.frombuffer(row.embedding, dtype=np.float32))
                embedders.add(row.embedder)
            else:
                vectors.append(np.zeros(384, dtype=np.float32))
        idx.kinds = np.array(kinds, dtype=object)
        idx.sources = np.array(sources, dtype=object)
        idx.niches = np.array(niches, dtype=object)
        idx.published = np.array(published, dtype=np.float64)
        idx.chunk_pos = {cid: i for i, cid in enumerate(idx.chunk_ids)}
        if vectors:
            idx.matrix = np.vstack(vectors).astype(np.float32)
        query_embedder = get_embedder().name
        idx.dense_ok = bool(vectors) and embedders == {query_embedder}
        if vectors and not idx.dense_ok:
            log.warning("index built with %s but queries use %s: vector search disabled", embedders, query_embedder)
        idx._build_bm25()
        idx.loaded_at = time.time()
        log.info("index %s loaded: %d chunks in %.1fs (dense=%s)", idx.version, idx.size,
                 time.perf_counter() - started, idx.dense_ok)
        return idx

    def _build_bm25(self) -> None:
        tmp: dict[str, dict[int, int]] = defaultdict(dict)
        lengths = []
        for i, text in enumerate(self.texts):
            toks = tokenize(text)
            lengths.append(len(toks))
            for tok in toks:
                tmp[tok][i] = tmp[tok].get(i, 0) + 1
        self.doc_len = np.array(lengths, dtype=np.float32)
        self.avgdl = float(self.doc_len.mean()) if lengths else 1.0
        self.postings = {
            term: (np.fromiter(d.keys(), dtype=np.int32), np.fromiter(d.values(), dtype=np.float32))
            for term, d in tmp.items()
        }

    # ------------------------------------------------------------------ scoring

    def bm25(self, query: str, k1: float = 1.2, b: float = 0.75) -> np.ndarray:
        scores = np.zeros(self.size, dtype=np.float32)
        n = self.size
        for term in set(tokenize(query)):
            post = self.postings.get(term)
            if post is None:
                continue
            docs, tf = post
            idf = math.log(1 + (n - len(docs) + 0.5) / (len(docs) + 0.5))
            denom = tf + k1 * (1 - b + b * self.doc_len[docs] / self.avgdl)
            scores[docs] += idf * tf * (k1 + 1) / denom
        return scores

    def dense(self, query: str) -> np.ndarray:
        if not self.dense_ok:
            return np.zeros(self.size, dtype=np.float32)
        with MODEL_SLOTS:
            qvec = get_embedder().embed([query])[0]
        return self.matrix @ qvec

    def embed(self, texts: list[str]) -> np.ndarray:
        return get_embedder().embed(texts)

    def mask(self, f: SearchFilters) -> np.ndarray:
        m = np.ones(self.size, dtype=bool)
        if f.kinds:
            m &= np.isin(self.kinds, [k.value for k in f.kinds])
        if f.sources:
            m &= np.isin(self.sources, f.sources)
        if f.niches:
            wanted = set(f.niches) | {nid for nid, name in self.niche_names.items() if name in f.niches}
            m &= np.isin(self.niches, list(wanted))
        if f.since is not None:
            since = f.since if f.since.tzinfo else f.since.replace(tzinfo=UTC)
            m &= np.nan_to_num(self.published, nan=-1) >= since.timestamp()
        if f.until is not None:
            until = f.until if f.until.tzinfo else f.until.replace(tzinfo=UTC)
            m &= np.nan_to_num(self.published, nan=np.inf) <= until.timestamp()
        if f.exclude_card_ids:
            m &= ~np.isin(np.array(self.card_ids, dtype=object), f.exclude_card_ids)
        return m

    @staticmethod
    def _top(scores: np.ndarray, mask: np.ndarray, k: int) -> list[int]:
        cand = np.where(mask & (scores > 0))[0]
        if cand.size == 0:
            return []
        if cand.size > k:
            part = np.argpartition(-scores[cand], k)[:k]
            cand = cand[part]
        return [int(i) for i in cand[np.argsort(-scores[cand], kind="stable")]]

    def search(
        self,
        query: str,
        top_k: int = 8,
        filters: SearchFilters | None = None,
        mode: str = "hybrid",
        rerank: bool = True,
        per_card: int = 1,
    ) -> tuple[list[Hit], str]:
        if self.size == 0:
            return [], "none"
        m = self.mask(filters or SearchFilters())
        kw = self._top(self.bm25(query), m, CANDIDATES) if mode in ("hybrid", "keyword") else []
        dense_scores = self.dense(query) if mode in ("hybrid", "vector") else None
        vec = self._top(dense_scores, m, CANDIDATES) if dense_scores is not None else []

        if mode == "keyword":
            fused = kw
        elif mode == "vector":
            fused = vec
        else:
            rrf: dict[int, float] = defaultdict(float)
            for rank, i in enumerate(kw):
                rrf[i] += 1.0 / (RRF_K + rank + 1)
            for rank, i in enumerate(vec):
                rrf[i] += 1.0 / (RRF_K + rank + 1)
            fused = sorted(rrf, key=lambda i: (-rrf[i], self.chunk_ids[i]))

        # one (or per_card) chunk per card keeps the evidence diverse
        seen: dict[str, int] = defaultdict(int)
        pool: list[int] = []
        for i in fused:
            if seen[self.card_ids[i]] >= per_card:
                continue
            seen[self.card_ids[i]] += 1
            pool.append(i)
            if len(pool) >= max(RERANK_POOL, top_k):
                break

        reranker_name = "none"
        if rerank and pool:
            reranker = get_reranker()
            reranker_name = reranker.name
            with MODEL_SLOTS:
                scores = reranker.score(query, [self.texts[i] for i in pool])
            order = sorted(range(len(pool)), key=lambda j: (-scores[j], self.chunk_ids[pool[j]]))
            return [Hit(pool[j], float(scores[j])) for j in order[:top_k]], reranker_name
        base = {i: (1.0 / (r + 1)) for r, i in enumerate(pool)}
        return [Hit(i, base[i]) for i in pool[:top_k]], reranker_name

    # ------------------------------------------------------------------ records

    def evidence(self, i: int, score: float = 0.0) -> EvidenceItem:
        card_id = self.card_ids[i]
        meta = self.card_meta.get(card_id, {})
        text = self.texts[i]
        published = meta.get("published_at")
        if published is not None and published.tzinfo is None:
            published = published.replace(tzinfo=UTC)
        return EvidenceItem(
            evidence_id=self.chunk_ids[i],
            card_id=card_id,
            quote=truncate(text, 360),
            source=self.sources[i],
            url=meta.get("url", ""),
            retrieved_at=datetime.now(UTC),
            card_name=meta.get("name", ""),
            kind=self.kinds[i],
            published_at=published,
            score=round(score, 4),
            flags=["instruction-like"] if looks_injected(text) else [],
            signals={k: float(v) for k, v in (meta.get("signals") or {}).items() if isinstance(v, int | float)},
        )

    def evidence_by_id(self, evidence_id: str) -> EvidenceItem | None:
        i = self.chunk_pos.get(evidence_id)
        return None if i is None else self.evidence(i)

    def card_vector(self, card_id: str) -> np.ndarray | None:
        i = self.chunk_pos.get(f"{card_id}#c0")
        return None if i is None or not self.dense_ok else self.matrix[i]
