"""Business rules of M2: accounts, profile versions, idea versions, verdict storage, cache keys."""

from __future__ import annotations

import uuid
from typing import Any

import bcrypt
from sqlalchemy.orm import Session

from ideagate_common.cache import Cache, make_key
from ideagate_common.schemas import Idea, StudentProfile, Verdict

from ..models import Approval, DimensionScoreRow, IdeaRow, IdeaVersion, Profile, User, VerdictRow
from ..repositories.store import IdeaRepo, ProfileRepo, RunRepo, UserRepo, VerdictRepo


class Conflict(Exception):
    pass


class NotFound(Exception):
    pass


class Unauthorized(Exception):
    pass


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


class AuthService:
    def __init__(self, s: Session) -> None:
        self.users = UserRepo(s)
        self.profiles = ProfileRepo(s)

    def register(self, email: str, password: str) -> str:
        email = email.strip().lower()
        if self.users.by_email(email):
            raise Conflict("email already registered")
        hashed = bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=10)).decode()
        user = self.users.add(User(id=new_id("u"), email=email, hash=hashed))
        self.profiles.save(Profile(user_id=user.id))
        return user.id

    def verify(self, email: str, password: str) -> str:
        user = self.users.by_email(email.strip().lower())
        if user is None or not bcrypt.checkpw(password.encode(), user.hash.encode()):
            raise Unauthorized("wrong email or password")
        return user.id


def profile_to_schema(p: Profile) -> StudentProfile:
    return StudentProfile(user_id=p.user_id, skills=p.skills, hours_per_week=p.hours, weeks_available=p.weeks,
                          team_size=p.team, compute=p.compute, goal=p.goal, interests=p.interests,
                          learning_goals=p.learning_goals, version=p.version)


class ProfileService:
    def __init__(self, s: Session) -> None:
        self.repo = ProfileRepo(s)

    def get(self, user_id: str) -> StudentProfile:
        p = self.repo.get(user_id)
        if p is None:
            raise NotFound("no profile")
        return profile_to_schema(p)

    def update(self, user_id: str, body: StudentProfile) -> StudentProfile:
        p = self.repo.get(user_id)
        if p is None:
            raise NotFound("no profile")
        p.skills, p.hours, p.weeks, p.team = body.skills, body.hours_per_week, body.weeks_available, body.team_size
        p.compute, p.goal, p.interests = body.compute.value, body.goal.value, body.interests
        p.learning_goals = body.learning_goals
        p.version += 1  # every change is a new version: cached verdicts for the old one stop matching
        self.repo.save(p)
        return profile_to_schema(p)


class IdeaService:
    def __init__(self, s: Session) -> None:
        self.repo = IdeaRepo(s)
        self.verdicts = VerdictRepo(s)

    def create(self, user_id: str, idea: Idea, note: str = "") -> dict[str, Any]:
        row = self.repo.add(IdeaRow(id=new_id("idea"), user_id=user_id, title=idea.title, source=idea.source))
        body = idea.model_copy(update={"id": row.id, "version": 1}).model_dump(mode="json")
        self.repo.add_version(IdeaVersion(idea_id=row.id, version=1, text=body, change_note=note or "first version"))
        return {"idea_id": row.id, "version": 1}

    def add_version(self, idea_id: str, idea: Idea, note: str) -> dict[str, Any]:
        if self.repo.get(idea_id) is None:
            raise NotFound("unknown idea")
        version = self.repo.latest_version_number(idea_id) + 1
        body = idea.model_copy(update={"id": idea_id, "version": version}).model_dump(mode="json")
        self.repo.add_version(IdeaVersion(idea_id=idea_id, version=version, text=body, change_note=note))
        return {"idea_id": idea_id, "version": version}

    def _version_json(self, v: IdeaVersion) -> dict[str, Any]:
        verdict = self.verdicts.latest_for_version(v.id)
        return {
            "version": v.version, "idea": v.text, "change_note": v.change_note, "created_at": v.created_at,
            "verdict": verdict.body if verdict else None,
        }

    def list_for_user(self, user_id: str) -> list[dict[str, Any]]:
        out = []
        for row in self.repo.for_user(user_id):
            versions = self.repo.versions(row.id)
            latest = self._version_json(versions[-1]) if versions else None
            out.append({"id": row.id, "title": row.title, "source": row.source, "created_at": row.created_at,
                        "versions": len(versions), "latest": latest})
        return out

    def get(self, idea_id: str) -> dict[str, Any]:
        row = self.repo.get(idea_id)
        if row is None:
            raise NotFound("unknown idea")
        return {"id": row.id, "user_id": row.user_id, "title": row.title, "source": row.source,
                "versions": [self._version_json(v) for v in self.repo.versions(idea_id)]}

    def version(self, idea_id: str, version: int) -> dict[str, Any]:
        v = self.repo.version(idea_id, version)
        if v is None:
            raise NotFound("unknown version")
        return self._version_json(v)

    def add_turn(self, idea_id: str, role: str, text: str) -> None:
        conv = self.repo.conversation(idea_id)
        conv.turns = [*conv.turns, {"role": role, "text": text[:2000]}]


class VerdictService:
    def __init__(self, s: Session) -> None:
        self.ideas = IdeaRepo(s)
        self.repo = VerdictRepo(s)

    def store(self, idea_id: str, version: int, verdict: Verdict, stage: str = "final",
              card: dict[str, Any] | None = None) -> int:
        v = self.ideas.version(idea_id, version)
        if v is None:
            raise NotFound("unknown idea version")
        row = VerdictRow(version_id=v.id, run_id=verdict.run_id, stage=stage, verdict=verdict.verdict.value,
                         stability=verdict.stability.value, score=verdict.score, confidence=verdict.confidence,
                         body={**verdict.model_dump(mode="json"), "card": card or {}, "stage": stage})
        scores = [DimensionScoreRow(dimension=s.dimension.value, score=s.score, conf=s.confidence,
                                    evidence=s.evidence_ids) for s in verdict.scores]
        return self.repo.add(row, scores).id


class RunService:
    def __init__(self, s: Session) -> None:
        self.repo = RunRepo(s)

    def approval(self, run_id: str, action: str, decision: str, estimate: float) -> None:
        self.repo.add_approval(Approval(run_id=run_id, action=action, decision=decision, estimate_usd=estimate))


class VerdictCache:
    """Verdict cache. The key always includes profile, rubric, engine and index versions."""

    def __init__(self, cache: Cache) -> None:
        self.cache = cache

    @staticmethod
    def key(idea: dict[str, Any], profile_version: int, rubric_version: str, engine_version: str,
            index_version: str, user_id: str) -> str:
        return make_key("verdict", {"profile": f"{user_id}.{profile_version}", "rubrics": rubric_version,
                                    "engine": engine_version, "index": index_version}, idea)
