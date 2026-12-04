"""M2 Profile, Session and Cache service (layered: routes -> services -> repositories)."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator

from fastapi import FastAPI
from sqlalchemy import text

from ideagate_common import settings
from ideagate_common.app import create_app
from ideagate_common.cache import Cache

from .db import get_engine
from .models import Base
from .routes.api import router


def _ready() -> bool:
    with get_engine().connect() as conn:
        conn.execute(text("SELECT 1"))
    return True


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # Production runs `alembic upgrade head` as a Job before rollout; dev and
    # tests may create the tables directly.
    if settings.env_bool("AUTO_CREATE_TABLES", settings.require_env("DATABASE_URL").startswith("sqlite")):
        Base.metadata.create_all(get_engine())
    yield


app = create_app("profile", title="M2 Profile, Session and Cache", ready_check=_ready, lifespan=lifespan)
app.state.cache = Cache("verdicts")
app.include_router(router)
