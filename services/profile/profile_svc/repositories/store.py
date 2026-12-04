"""Repositories: the only code that touches M2's tables."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    Approval,
    Conversation,
    DimensionScoreRow,
    IdeaRow,
    IdeaVersion,
    Profile,
    RunRow,
    TraceIndex,
    User,
    VerdictRow,
)


class UserRepo:
    def __init__(self, s: Session) -> None:
        self.s = s

    def by_email(self, email: str) -> User | None:
        return self.s.scalars(select(User).where(User.email == email)).first()

    def add(self, user: User) -> User:
        self.s.add(user)
        self.s.flush()
        return user


class ProfileRepo:
    def __init__(self, s: Session) -> None:
        self.s = s

    def get(self, user_id: str) -> Profile | None:
        return self.s.get(Profile, user_id)

    def save(self, profile: Profile) -> Profile:
        self.s.add(profile)
        self.s.flush()
        return profile


class IdeaRepo:
    def __init__(self, s: Session) -> None:
        self.s = s

    def add(self, idea: IdeaRow) -> IdeaRow:
        self.s.add(idea)
        self.s.flush()
        return idea

    def get(self, idea_id: str) -> IdeaRow | None:
        return self.s.get(IdeaRow, idea_id)

    def for_user(self, user_id: str) -> list[IdeaRow]:
        return list(self.s.scalars(select(IdeaRow).where(IdeaRow.user_id == user_id).order_by(IdeaRow.created_at.desc())))

    def versions(self, idea_id: str) -> list[IdeaVersion]:
        return list(self.s.scalars(select(IdeaVersion).where(IdeaVersion.idea_id == idea_id).order_by(IdeaVersion.version)))

    def version(self, idea_id: str, version: int) -> IdeaVersion | None:
        return self.s.scalars(select(IdeaVersion).where(IdeaVersion.idea_id == idea_id,
                                                         IdeaVersion.version == version)).first()

    def latest_version_number(self, idea_id: str) -> int:
        return int(self.s.scalar(select(func.max(IdeaVersion.version)).where(IdeaVersion.idea_id == idea_id)) or 0)

    def add_version(self, row: IdeaVersion) -> IdeaVersion:
        self.s.add(row)
        self.s.flush()
        return row

    def conversation(self, idea_id: str) -> Conversation:
        conv = self.s.scalars(select(Conversation).where(Conversation.idea_id == idea_id)).first()
        if conv is None:
            conv = Conversation(idea_id=idea_id, turns=[])
            self.s.add(conv)
            self.s.flush()
        return conv


class VerdictRepo:
    def __init__(self, s: Session) -> None:
        self.s = s

    def add(self, row: VerdictRow, scores: list[DimensionScoreRow]) -> VerdictRow:
        self.s.add(row)
        self.s.flush()
        for sc in scores:
            sc.verdict_id = row.id
            self.s.add(sc)
        self.s.flush()
        return row

    def latest_for_version(self, version_id: int) -> VerdictRow | None:
        return self.s.scalars(select(VerdictRow).where(VerdictRow.version_id == version_id)
                              .order_by(VerdictRow.id.desc())).first()

    def distribution(self, since: datetime | None = None, until: datetime | None = None) -> dict[str, int]:
        q = select(VerdictRow.verdict, func.count()).where(VerdictRow.stage == "final")
        if since:
            q = q.where(VerdictRow.created_at >= since)
        if until:
            q = q.where(VerdictRow.created_at < until)
        return {v: int(n) for v, n in self.s.execute(q.group_by(VerdictRow.verdict))}


class RunRepo:
    def __init__(self, s: Session) -> None:
        self.s = s

    def get(self, run_id: str) -> RunRow | None:
        return self.s.get(RunRow, run_id)

    def upsert(self, run_id: str, **fields: Any) -> RunRow:
        row = self.s.get(RunRow, run_id)
        if row is None:
            row = RunRow(id=run_id, **fields)
            self.s.add(row)
        else:
            for k, v in fields.items():
                setattr(row, k, v)
            row.updated_at = datetime.now(UTC)
        self.s.flush()
        return row

    def for_user(self, user_id: str, limit: int = 50) -> list[RunRow]:
        return list(self.s.scalars(select(RunRow).where(RunRow.user_id == user_id)
                                   .order_by(RunRow.created_at.desc()).limit(limit)))

    def add_approval(self, row: Approval) -> None:
        self.s.add(row)
        self.s.flush()

    def upsert_trace_index(self, run_id: str, **fields: Any) -> None:
        row = self.s.get(TraceIndex, run_id)
        if row is None:
            self.s.add(TraceIndex(run_id=run_id, **fields))
        else:
            for k, v in fields.items():
                setattr(row, k, v)
        self.s.flush()
