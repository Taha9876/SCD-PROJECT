"""Freshness and coverage of the knowledge base (feeds M13 drift reports)."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ideagate_common.kbdb import Card, CardSource, Chunk, IngestionRun, Niche, get_meta


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def freshness_report(session: Session, stale_hours: int = 48) -> dict[str, Any]:
    now = datetime.now(UTC)
    by_source: dict[str, dict[str, Any]] = {}
    fetched: dict[str, list[datetime]] = defaultdict(list)
    published_age: dict[str, list[float]] = defaultdict(list)
    for source, fetched_at, published_at in session.execute(select(Card.source, Card.fetched_at, Card.published_at)):
        f = _aware(fetched_at)
        if f:
            fetched[source].append(f)
        p = _aware(published_at)
        if p:
            published_age[source].append((now - p).days)
    for source, times in fetched.items():
        newest = max(times)
        by_source[source] = {
            "cards": len(times),
            "newest_fetch": newest.isoformat(),
            "hours_since_fetch": round((now - newest).total_seconds() / 3600, 1),
            "fetched_last_7d": round(sum(1 for t in times if now - t < timedelta(days=7)) / len(times), 3),
            "median_age_days": median(published_age[source]) if published_age[source] else None,
            "stale": (now - newest) > timedelta(hours=stale_hours),
        }
    platforms = session.execute(select(CardSource.card_id, func.count(func.distinct(CardSource.platform)))
                                .group_by(CardSource.card_id)).all()
    multi = sum(1 for _, n in platforms if n > 1)
    niche_sizes = [n for (n,) in session.execute(select(Niche.size))]
    last_run = session.scalars(select(IngestionRun).order_by(IngestionRun.started_at.desc()).limit(1)).first()
    return {
        "generated_at": now.isoformat(),
        "index_version": get_meta(session, "index_version"),
        "embedder": get_meta(session, "embedder"),
        "cards": sum(v["cards"] for v in by_source.values()),
        "chunks": int(session.scalar(select(func.count()).select_from(Chunk)) or 0),
        "sources": by_source,
        "cards_on_multiple_platforms": multi,
        "niches": len(niche_sizes),
        "niche_coverage": {
            "with_20_plus_cards": sum(1 for n in niche_sizes if n >= 20),
            "smallest": min(niche_sizes) if niche_sizes else 0,
            "largest": max(niche_sizes) if niche_sizes else 0,
        },
        "last_ingestion": None if last_run is None else {
            "run_id": last_run.run_id, "added": last_run.added, "updated": last_run.updated,
            "merged": last_run.merged, "dropped": last_run.dropped, "status": last_run.status,
        },
    }
