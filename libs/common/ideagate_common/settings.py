"""Environment-driven settings.

Nothing here falls back to ``localhost``: an image that silently talks to
localhost works on a laptop and breaks on the cluster (guide Section 12).
Service addresses must come from the environment (Compose, ConfigMap or the
local dev runner).
"""

from __future__ import annotations

import os


class MissingSetting(RuntimeError):
    """A required environment variable is not set."""


def env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    return value


def require_env(name: str) -> str:
    value = env(name)
    if value is None:
        raise MissingSetting(f"environment variable {name} is required")
    return value


def env_int(name: str, default: int) -> int:
    value = env(name)
    return int(value) if value is not None else default


def env_float(name: str, default: float) -> float:
    value = env(name)
    return float(value) if value is not None else default


def env_bool(name: str, default: bool = False) -> bool:
    value = env(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def service_url(name: str) -> str:
    """Base URL of another module, e.g. ``service_url("kb")`` reads ``KB_URL``."""
    return require_env(f"{name.upper()}_URL").rstrip("/")
