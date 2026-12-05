"""Raw items -> cards: normalise, dedupe/merge, chunk, embed, index.

Repeatable without duplicates: card ids come from the product URL, every
known URL of a card is kept as an alias, and chunks are re-embedded only when
their text (or the embedder) changed. Running the same input twice changes
nothing.
"""

from __future__ import annotations

import hashlib
import logging
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ideagate_common.embedder import get_embedder
from ideagate_common.kbdb import (
    Card,
    CardAlias,
    CardSource,
    Chunk,
    IngestionRun,
    RawItem,
    count,
    set_meta,
    to_bytes,
)
from ideagate_common.text import canonical_url, domain_of, normalize_name, stable_id

from .normalize import CardDraft, Dropped, normalize_raw

log = logging.getLogger("ingestion")

CHUNK_WORDS = 90
CHUNK_OVERLAP = 20
MAX_CHUNKS = 4


@dataclass
class IngestReport:
    run_id: str
    processed: int = 0
    added: int = 0
    updated: int = 0
    merged: int = 0
    unchanged: int = 0
    dropped: int = 0
    removed: int = 0
    chunks_embedded: int = 0
    seconds: float = 0.0
    drop_reasons: dict[str, int] = field(default_factory=dict)
    by_source: dict[str, int] = field(default_factory=dict)
    index_version: str = ""

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def content_hash(draft: CardDraft) -> str:
    blob = "|".join([draft.name, draft.summary, draft.problem, draft.text, ",".join(draft.niche_tags), draft.stage])
    return hashlib.sha256(blob.encode()).hexdigest()


def chunk_texts(card: Card) -> list[str]:
    head = f"{card.name}. {card.summary}"
    if card.problem and card.problem != card.summary:
        head += f" Problem: {card.problem}"
    if card.customer:
        head += f" For: {card.customer}."
    if card.niche_tags:
        head += f" Tags: {', '.join(card.niche_tags[:6])}."
    chunks = [head[:1200]]
    words = (card.text or "").split()
    if len(words) > 12 and card.text.strip() not in head:
        step = CHUNK_WORDS - CHUNK_OVERLAP
        for start in range(0, len(words), step):
            piece = " ".join(words[start : start + CHUNK_WORDS])
            # Prefix the card name so a chunk on its own still says what it is about.
            chunks.append(f"{card.name}: {piece}")
            if len(chunks) >= MAX_CHUNKS or start + CHUNK_WORDS >= len(words):
                break
    return chunks


def _find_existing(session: Session, draft: CardDraft, pending: dict[str, str]) -> str | None:
    for alias in draft.aliases:
        if alias in pending:
            return pending[alias]
    if draft.aliases:
        row = session.execute(select(CardAlias.card_id).where(CardAlias.alias.in_(draft.aliases))).first()
        if row:
            return str(row[0])
    return None


def _apply(card: Card, draft: CardDraft) -> None:
    card.name = draft.name
    card.summary = draft.summary
    card.problem = draft.problem
    card.customer = draft.customer
    card.niche_tags = draft.niche_tags
    card.stage = draft.stage
    card.funding_usd = draft.funding_usd
    card.kind = draft.kind
    card.text = draft.text
    card.signals = draft.signals
    card.content_hash = content_hash(draft)
    card.updated_at = datetime.now(UTC)


def ingest(
    factory: sessionmaker[Session],
    *,
    raw_ids: list[str] | None = None,
    source: str | None = None,
    limit: int | None = None,
    reembed_all: bool = False,
) -> IngestReport:
    started = time.perf_counter()
    report = IngestReport(run_id=f"ingest_{uuid.uuid4().hex[:8]}")
    reasons: Counter[str] = Counter()
    touched: set[str] = set()

    with factory() as session:
        run = IngestionRun(run_id=report.run_id, source=source or ("on-demand" if raw_ids else "all"))
        session.add(run)
        session.commit()

        query = select(RawItem)
        if raw_ids:
            query = query.where(RawItem.id.in_(raw_ids))
        else:
            query = query.where(RawItem.status == "pending")
        if source:
            query = query.where(RawItem.source == source)
        query = query.order_by(RawItem.source, RawItem.id)
        if limit:
            query = query.limit(limit)

        pending_alias: dict[str, str] = {}
        for raw in session.scalars(query):
            report.processed += 1
            try:
                draft = normalize_raw(raw.source, raw.payload, raw.url)
            except Dropped as exc:
                raw.status = "dropped"
                reasons[str(exc)] += 1
                report.dropped += 1
                report.removed += _retract(session, raw.id)
                continue

            existing_id = _find_existing(session, draft, pending_alias)
            if existing_id is None:
                primary = draft.aliases[0] if draft.aliases else f"{raw.source}:{raw.external_id}"
                card_id = stable_id("card", primary)
                card = session.get(Card, card_id)
            else:
                card_id = existing_id
                card = session.get(Card, card_id)

            if card is None:
                card = Card(
                    id=card_id, source=draft.source, url=draft.product_url,
                    canonical_url=canonical_url(draft.product_url), domain=domain_of(draft.product_url),
                    name_key=normalize_name(draft.name), published_at=draft.published_at,
                    fetched_at=raw.fetched_at, kind=draft.kind,
                )
                _apply(card, draft)
                session.add(card)
                report.added += 1
                touched.add(card_id)
            elif card.source == draft.source:
                # Same platform again: refresh the card if its content changed.
                if card.content_hash != content_hash(draft):
                    _apply(card, draft)
                    report.updated += 1
                    touched.add(card_id)
                else:
                    report.unchanged += 1
                card.fetched_at = max(_aware(card.fetched_at), _aware(raw.fetched_at))
            else:
                # Same product seen on another platform: keep the card, add the source and signals.
                merged_signals = dict(card.signals or {})
                for key, value in draft.signals.items():
                    merged_signals.setdefault(key, value)
                card.signals = merged_signals
                card.niche_tags = list(dict.fromkeys((card.niche_tags or []) + draft.niche_tags))[:12]
                if draft.published_at and (card.published_at is None or draft.published_at < _aware(card.published_at)):
                    card.published_at = draft.published_at
                if len(draft.text) > len(card.text or "") and draft.kind == card.kind:
                    card.text = draft.text
                    touched.add(card_id)
                report.merged += 1

            exists = session.execute(
                select(CardSource.id).where(
                    CardSource.card_id == card_id, CardSource.platform == draft.source,
                    CardSource.url == draft.platform_url,
                )
            ).first()
            if not exists:
                session.add(CardSource(card_id=card_id, platform=draft.source, url=draft.platform_url,
                                       raw_id=raw.id, fetched_at=raw.fetched_at))
            for alias in draft.aliases:
                if alias not in pending_alias and session.get(CardAlias, alias) is None:
                    session.add(CardAlias(alias=alias, card_id=card_id))
                pending_alias[alias] = card_id
            raw.status = "processed"
            report.by_source[raw.source] = report.by_source.get(raw.source, 0) + 1
            if report.processed % 500 == 0:
                session.flush()
        session.commit()

        report.chunks_embedded = build_chunks(session, None if reembed_all else touched, reembed_all=reembed_all)
        if report.added or report.updated or report.merged or report.chunks_embedded or report.removed:
            report.index_version = f"{datetime.now(UTC):%Y%m%d%H%M%S}-{count(session, Card)}"
            set_meta(session, "index_version", report.index_version)
            set_meta(session, "embedder", get_embedder().name)
        set_meta(session, "last_ingest", datetime.now(UTC).isoformat())
        report.drop_reasons = dict(reasons)
        report.seconds = round(time.perf_counter() - started, 2)
        run = session.get(IngestionRun, report.run_id)
        assert run is not None
        run.finished_at = datetime.now(UTC)
        run.added, run.updated, run.merged, run.dropped = report.added, report.updated, report.merged, report.dropped
        run.chunks_embedded = report.chunks_embedded
        run.status = "ok"
        run.notes = {"drop_reasons": report.drop_reasons, "by_source": report.by_source, "unchanged": report.unchanged}
        session.commit()
    log.info("ingest %s", report.as_dict())
    return report


def _retract(session: Session, raw_id: str) -> int:
    """A raw item that no longer passes the rules takes its card source (and an orphaned card) with it."""
    rows = session.scalars(select(CardSource).where(CardSource.raw_id == raw_id)).all()
    removed = 0
    for row in rows:
        card_id = row.card_id
        session.delete(row)
        session.flush()
        left = session.execute(select(CardSource.id).where(CardSource.card_id == card_id)).first()
        if left is None and (card := session.get(Card, card_id)) is not None:
            for model in (Chunk, CardAlias):
                for dep in session.scalars(select(model).where(model.card_id == card_id)):
                    session.delete(dep)
            session.delete(card)
            removed += 1
    return removed


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def build_chunks(session: Session, card_ids: set[str] | None, *, reembed_all: bool = False, batch: int = 256,
                 commit_every: int = 400) -> int:
    """(Re)chunk the given cards (all when None) and embed chunks whose text changed.

    Commits every ``commit_every`` cards, so a long first build can be stopped
    and resumed: finished cards are skipped next time (their text hashes match).
    """
    embedder = get_embedder()
    if card_ids is not None:
        if not card_ids:
            return 0
        ids = sorted(card_ids)
    else:
        ids = [cid for (cid,) in session.execute(select(Card.id).order_by(Card.id))]
    total = 0
    for start in range(0, len(ids), commit_every):
        cards = session.scalars(select(Card).where(Card.id.in_(ids[start : start + commit_every]))).all()
        existing_rows = session.scalars(select(Chunk).where(Chunk.card_id.in_([c.id for c in cards]))).all()
        by_card: dict[str, dict[int, Chunk]] = {}
        for row in existing_rows:
            by_card.setdefault(row.card_id, {})[row.ord] = row
        to_embed: list[Chunk] = []
        for card in cards:
            existing = by_card.get(card.id, {})
            for ord_, text in enumerate(chunk_texts(card)):
                h = hashlib.sha256(text.encode()).hexdigest()
                chunk = existing.pop(ord_, None)
                if chunk is None:
                    chunk = Chunk(chunk_id=f"{card.id}#c{ord_}", card_id=card.id, ord=ord_, text=text, text_hash="",
                                  kind=card.kind, source=card.source, published_at=card.published_at)
                    session.add(chunk)
                chunk.kind, chunk.source, chunk.published_at = card.kind, card.source, card.published_at
                if reembed_all or chunk.text_hash != h or chunk.embedder != embedder.name or chunk.embedding is None:
                    chunk.text = text
                    chunk.text_hash = h
                    to_embed.append(chunk)
            for stale in existing.values():
                session.delete(stale)
        for b in range(0, len(to_embed), batch):
            part = to_embed[b : b + batch]
            vectors = embedder.embed([c.text for c in part])
            for chunk, vec in zip(part, vectors, strict=True):
                chunk.embedding = to_bytes(vec)
                chunk.embedder = embedder.name
        session.commit()
        total += len(to_embed)
        log.info("chunks: %d/%d cards, %d embedded", min(start + commit_every, len(ids)), len(ids), total)
    return total
