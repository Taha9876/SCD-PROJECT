"""Request-scoped context that follows a run across services.

The gateway's run id and the caller's step id travel as ``X-Run-Id`` and
``X-Parent-Step`` headers; every service puts them into these context
variables, and every trace record and outbound call reads them back. That is
what links all steps of one run into a single tree in M13.
"""

from __future__ import annotations

from contextvars import ContextVar

run_id_var: ContextVar[str | None] = ContextVar("run_id", default=None)
parent_step_var: ContextVar[str | None] = ContextVar("parent_step", default=None)
request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
user_id_var: ContextVar[str | None] = ContextVar("user_id", default=None)


def outbound_headers() -> dict[str, str]:
    headers: dict[str, str] = {}
    if (run_id := run_id_var.get()) is not None:
        headers["X-Run-Id"] = run_id
    if (step := parent_step_var.get()) is not None:
        headers["X-Parent-Step"] = step
    if (rid := request_id_var.get()) is not None:
        headers["X-Request-Id"] = rid
    if (uid := user_id_var.get()) is not None:
        headers["X-User-Id"] = uid
    return headers
