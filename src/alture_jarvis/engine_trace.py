"""Per-job attribution for engine calls. Background work has no active turn."""

from contextlib import contextmanager
from contextvars import ContextVar
from typing import NamedTuple


class Turn(NamedTuple):
    job_id: str
    mode: str
    session_id: str


active_turn: ContextVar[Turn | None] = ContextVar("sonjari_active_turn", default=None)


@contextmanager
def job_turn(job):
    payload = job.get("payload") or {}
    mode = "code" if payload.get("workspace_mode") == "code" else "cowork"
    turn = Turn(str(job["id"]), mode, str(payload.get("session_id") or "")) if job.get("kind") == "chat" else None
    token = active_turn.set(turn)
    try:
        yield
    finally:
        active_turn.reset(token)
