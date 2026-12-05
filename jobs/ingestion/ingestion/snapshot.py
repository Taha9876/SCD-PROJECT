"""Snapshot of fetched data, so the system never depends on a website being up.

The snapshot holds raw items (what the scouts fetched, with fetch time).
Importing it and running the pipeline rebuilds the same cards, which also
makes the pipeline's repeatability testable.
"""

from __future__ import annotations

import gzip
import json
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ideagate_common.kbdb import RawItem


def export_raw(factory: sessionmaker[Session], path: Path, statuses: tuple[str, ...] = ("processed", "pending")) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with factory() as session, gzip.open(path, "wt", encoding="utf-8") as fh:
        for raw in session.scalars(select(RawItem).where(RawItem.status.in_(statuses)).order_by(RawItem.id)):
            fh.write(json.dumps({
                "id": raw.id, "source": raw.source, "external_id": raw.external_id, "url": raw.url,
                "payload": raw.payload, "payload_hash": raw.payload_hash, "fetched_at": raw.fetched_at.isoformat(),
            }, sort_keys=True) + "\n")
            n += 1
    return n


def import_raw(factory: sessionmaker[Session], path: Path) -> dict[str, int]:
    counts = {"inserted": 0, "updated": 0, "unchanged": 0}
    opener = gzip.open if path.suffix == ".gz" else open
    with factory() as session, opener(path, "rt", encoding="utf-8") as fh:
        for i, line in enumerate(fh):
            row = json.loads(line)
            counts[upsert_raw(session, row)] += 1
            if i % 1000 == 0:
                session.flush()
        session.commit()
    return counts


def upsert_raw(session: Session, row: dict, scout_run: str | None = None) -> str:
    existing = session.get(RawItem, row["id"])
    fetched = row.get("fetched_at")
    fetched_at = datetime.fromisoformat(fetched) if isinstance(fetched, str) else fetched
    if existing is None:
        session.add(RawItem(
            id=row["id"], source=row["source"], external_id=row["external_id"], url=row["url"],
            payload=row["payload"], payload_hash=row["payload_hash"], fetched_at=fetched_at,
            status="pending", scout_run=scout_run,
        ))
        return "inserted"
    if existing.payload_hash != row["payload_hash"]:
        existing.payload = row["payload"]
        existing.payload_hash = row["payload_hash"]
        existing.fetched_at = fetched_at
        existing.status = "pending"
        existing.scout_run = scout_run
        return "updated"
    return "unchanged"
