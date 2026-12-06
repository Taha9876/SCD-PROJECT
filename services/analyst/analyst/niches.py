"""Niches, monthly trends and gaps (M7).

1. Spherical k-means (k-means++ seeding, fixed seed) over each card's head
   embedding groups cards into niches.
2. c-TF-IDF over names, summaries and tags names each niche.
3. Each niche gets a 24-month series of launches (products, repos) and
   mentions (problem posts), a trend slope and a status: rising, flat,
   saturated or declining.
4. Gaps: problem posts whose nearest existing product is far away, grouped
   when they ask for the same thing. They feed the Ideator (M8) and the
   differentiation scorer (M9).
"""

from __future__ import annotations

import logging
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import numpy as np
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from ideagate_common.kbdb import Card, Chunk, Gap, Niche, NicheStat, set_meta, to_bytes
from ideagate_common.text import stable_id, tokenize, truncate

log = logging.getLogger("analyst")

SEED = 7
MONTHS = 24
GENERIC = set(
    """platform software solution company startup help helps make easy simple fast best first world people way
    open source based powered using free online modern built need want get new tool tools app apps service services
    team teams use user users product products work working data system build building create lets let api your
    like one more better time every across within without simply automatically today make makes anyone else era
    stay keep made wrote written looking scratch port solo play run runs hn show ask thing things good""".split()
)
GAP_MAX_SIM = 0.60
GAP_GROUP_SIM = 0.72
FEATURE_RE = re.compile(
    r"\b(?:wish(?: there was| it had| i could)?|would love|would like|need(?:s)?|no way to|can't|cannot|missing|lacks?)"
    r"\s+(?:a |an |to |the )?([a-z][a-z0-9 \-/]{6,60}?)(?:[.,;!?)]|$)",
    re.I,
)


def spherical_kmeans(x: np.ndarray, k: int, iters: int = 30, seed: int = SEED) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    n = x.shape[0]
    k = max(1, min(k, n))
    centers = [x[int(rng.integers(n))]]
    dist = 1.0 - x @ centers[0]
    for _ in range(1, k):
        probs = np.clip(dist, 0, None) ** 2
        total = probs.sum()
        choice = int(rng.integers(n)) if total <= 0 else int(rng.choice(n, p=probs / total))
        centers.append(x[choice])
        dist = np.minimum(dist, 1.0 - x @ x[choice])
    c = np.vstack(centers).astype(np.float32)
    labels = np.zeros(n, dtype=np.int64)
    for _ in range(iters):
        labels = (x @ c.T).argmax(axis=1)
        new = np.zeros_like(c)
        np.add.at(new, labels, x)
        norms = np.linalg.norm(new, axis=1, keepdims=True)
        empty = norms[:, 0] == 0
        new[~empty] /= norms[~empty]
        new[empty] = c[empty]
        if np.allclose(new, c, atol=1e-5):
            c = new
            break
        c = new
    return labels, c


def month_key(ts: datetime | None) -> str | None:
    if ts is None:
        return None
    return f"{ts.year:04d}-{ts.month:02d}"


def last_months(n: int = MONTHS, now: datetime | None = None) -> list[str]:
    """The last ``n`` complete months (the current, partial month is left out)."""
    now = now or datetime.now(UTC)
    y, m = now.year, now.month - 1
    if m == 0:
        y, m = y - 1, 12
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return list(reversed(out))


def trend(series: list[float], totals: list[float] | None = None) -> tuple[float, float]:
    """(slope, growth) of the niche's share of all activity over the last 12 months.

    Using the share instead of raw counts removes collection effects that hit
    every niche alike (for example older GitHub repos having more stars).
    slope: least-squares change in share per month, relative to the mean share.
    growth: mean share of the last 6 months vs the 6 before, minus 1.
    """
    s = np.array(series[-12:], dtype=float)
    t = np.array(totals[-12:], dtype=float) if totals else np.ones_like(s)
    share = np.divide(s, t, out=np.zeros_like(s), where=t > 0)
    if len(share) < 2 or not share.any():
        return 0.0, 0.0
    mean = share.mean()
    slope = float(np.polyfit(np.arange(len(share)), share, 1)[0] / mean) if mean else 0.0
    recent, before = share[-6:].mean(), share[:-6].mean()
    growth = (recent - before) / before if before > 0 else (1.0 if recent > 0 else 0.0)
    return round(slope, 4), round(float(growth), 3)


def name_niches(labels: np.ndarray, docs: list[str], tags: list[list[str]], k: int) -> tuple[list[str], list[list[str]]]:
    per_cluster: list[Counter[str]] = [Counter() for _ in range(k)]
    tag_counts: list[Counter[str]] = [Counter() for _ in range(k)]
    sizes = Counter(labels.tolist())
    for lab, doc, tg in zip(labels.tolist(), docs, tags, strict=True):
        per_cluster[lab].update(t for t in tokenize(doc, stem=False) if t not in GENERIC and len(t) > 2 and not t.isdigit())
        tag_counts[lab].update(t for t in tg if t)
    freq = Counter()
    for c in per_cluster:
        freq.update(c)
    avg_words = sum(sum(c.values()) for c in per_cluster) / max(k, 1)
    names, keywords = [], []
    for i in range(k):
        scored = sorted(
            ((tf * math.log(1 + avg_words / freq[t]), t) for t, tf in per_cluster[i].items() if tf >= 3),
            reverse=True,
        )
        top = [t for _, t in scored[:8]]
        tag, tag_n = (tag_counts[i].most_common(1) or [("", 0)])[0]
        label_terms = [t for t in top if t not in tag.lower().split()][:2]
        if tag and tag_n >= 0.2 * max(sizes.get(i, 1), 1):
            head = tag.split("->")[-1].strip().replace("-", " ").title()
            name = f"{head}: {', '.join(label_terms)}" if label_terms else head
        else:
            name = ", ".join(t.title() for t in top[:3]) or f"Niche {i}"
        names.append(name[:120])
        keywords.append(top)
    return names, keywords


@dataclass
class RecomputeReport:
    niches: int
    cards: int
    gaps: int
    statuses: dict[str, int]
    seconds: float

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def recompute(session: Session, k: int | None = None) -> RecomputeReport:
    started = datetime.now(UTC)
    rows = session.execute(
        select(Card.id, Card.kind, Card.source, Card.name, Card.summary, Card.niche_tags, Card.published_at,
               Card.signals, Chunk.embedding)
        .join(Chunk, (Chunk.card_id == Card.id) & (Chunk.ord == 0))
    ).all()
    rows = [r for r in rows if r.embedding]
    if not rows:
        return RecomputeReport(0, 0, 0, {}, 0.0)
    x = np.vstack([np.frombuffer(r.embedding, dtype=np.float32) for r in rows])
    k = k or int(min(60, max(8, round(math.sqrt(len(rows) / 4)))))
    labels, centers = spherical_kmeans(x, k)
    docs = [f"{r.name} {r.summary}" for r in rows]
    names, keywords = name_niches(labels, docs, [list(r.niche_tags or []) for r in rows], k)

    months = last_months()
    launches: dict[int, Counter[str]] = defaultdict(Counter)
    mentions: dict[int, Counter[str]] = defaultdict(Counter)
    for lab, r in zip(labels.tolist(), rows, strict=True):
        ts = r.published_at.replace(tzinfo=UTC) if r.published_at and r.published_at.tzinfo is None else r.published_at
        mk = month_key(ts)
        if mk is None:
            continue
        if r.kind == "complaint":
            mentions[lab][mk] += 1
        else:
            launches[lab][mk] += 1
            if r.source == "hackernews":
                mentions[lab][mk] += 1  # a launch thread is also discussion

    session.execute(update(Card).values(niche_id=None))
    session.execute(delete(Gap))
    session.execute(delete(NicheStat))
    session.execute(delete(Niche))
    niche_ids = [stable_id("niche", names[i], str(i), length=8) for i in range(k)]
    sizes = Counter(labels.tolist())
    launches_12 = {i: sum(launches[i][m] for m in months[-12:]) for i in range(k)}
    sat_cut = float(np.percentile(list(launches_12.values()), 75)) if launches_12 else 0.0
    statuses: Counter[str] = Counter()
    totals = [sum(launches[i][m] + mentions[i][m] for i in range(k)) for m in months]
    trends = [trend([launches[i][m] + mentions[i][m] for m in months], totals) for i in range(k)]
    growths = np.array([g for _, g in trends])
    # Rising and declining are relative to the other niches (top and bottom fifth),
    # with a minimum size so noise in a tiny niche does not count.
    rise_cut = max(0.15, float(np.percentile(growths, 80)))
    fall_cut = min(-0.15, float(np.percentile(growths, 20)))
    for i in range(k):
        slope, growth = trends[i]
        if growth >= rise_cut and slope > 0:
            status = "rising"
        elif growth <= fall_cut and slope < 0:
            status = "declining"
        elif launches_12[i] >= sat_cut and launches_12[i] >= 12:
            status = "saturated"
        else:
            status = "flat"
        statuses[status] += 1
        session.add(Niche(
            id=niche_ids[i], name=names[i], keywords=keywords[i], size=int(sizes.get(i, 0)), trend_slope=slope,
            status=status, launches_12m=int(launches_12[i]),
            mentions_12m=int(sum(mentions[i][m] for m in months[-12:])), centroid=to_bytes(centers[i]),
        ))
        for m in months:
            session.add(NicheStat(niche_id=niche_ids[i], month=m, launches=launches[i][m], mentions=mentions[i][m]))
    session.flush()
    for i in range(k):
        ids = [rows[j].id for j in np.where(labels == i)[0]]
        for start in range(0, len(ids), 900):
            session.execute(update(Card).where(Card.id.in_(ids[start : start + 900])).values(niche_id=niche_ids[i]))
    session.flush()
    n_gaps = find_gaps(session, rows, x, labels, niche_ids)
    set_meta(session, "niches_version", f"{datetime.now(UTC):%Y%m%d%H%M%S}-k{k}")
    session.commit()
    secs = (datetime.now(UTC) - started).total_seconds()
    return RecomputeReport(k, len(rows), n_gaps, dict(statuses), round(secs, 2))


def find_gaps(session: Session, rows: list[Any], x: np.ndarray, labels: np.ndarray, niche_ids: list[str]) -> int:
    kinds = np.array([r.kind for r in rows])
    supply_idx = np.where(kinds != "complaint")[0]
    pain_idx = np.where(kinds == "complaint")[0]
    if len(pain_idx) == 0 or len(supply_idx) == 0:
        return 0
    sims = x[pain_idx] @ x[supply_idx].T
    nearest = sims.argmax(axis=1)
    nearest_sim = sims.max(axis=1)
    total = 0
    for lab in sorted(set(labels[pain_idx].tolist())):
        members = [j for j in range(len(pain_idx)) if labels[pain_idx[j]] == lab and nearest_sim[j] < GAP_MAX_SIM]
        members.sort(key=lambda j: -_engagement(rows[pain_idx[j]]))
        used: set[int] = set()
        made = 0
        for j in members:
            if j in used or made >= 6:
                continue
            group = [g for g in members if g not in used and float(x[pain_idx[j]] @ x[pain_idx[g]]) >= GAP_GROUP_SIM]
            used.update(group)
            posts = [rows[pain_idx[g]] for g in group]
            demand = sum(_engagement(p) for p in posts)
            supply = float(np.mean([nearest_sim[g] for g in group]))
            near = rows[supply_idx[nearest[j]]]
            title = truncate(re.sub(r"^ask hn\s*[:\-–]\s*", "", posts[0].name, flags=re.I), 140)
            features = []
            for p in posts:
                for m in FEATURE_RE.finditer(f"{p.name}. {p.summary}"):
                    features.append(m.group(1).strip())
            session.add(Gap(
                id=stable_id("gap", niche_ids[lab], posts[0].id, length=8), niche_id=niche_ids[lab], title=title,
                statement=(f"{len(posts)} post(s) ask for this; the closest existing product is "
                           f"'{near.name}' (similarity {supply:.2f})."),
                evidence_ids=[f"{p.id}#c0" for p in posts][:8],
                missing_features=list(dict.fromkeys(features))[:5],
                demand=round(demand, 3), supply=round(supply, 3), gap_score=round(demand * (1 - supply), 3),
            ))
            made += 1
            total += 1
    session.flush()
    return total


def _engagement(row: Any) -> float:
    s = row.signals or {}
    return 1.0 + math.log1p(float(s.get("points", 0))) + 0.5 * math.log1p(float(s.get("comments", 0)))
