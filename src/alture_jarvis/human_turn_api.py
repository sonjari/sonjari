"""Authenticated local UI routes, shared by site-independent recipes and export recipes."""
from __future__ import annotations

from typing import Annotated, Literal
import asyncio
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .human_turn import HumanTurns
from .human_turn_approval import HumanTurnApprovals, consume_native_click
from .move_providers import GUIDES

Label = Annotated[str, Field(min_length=1, max_length=256)]
LocalPath = Annotated[str, Field(min_length=1, max_length=4096)]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Recipe(Payload):
    recipe_id: Label
    instruction: Annotated[str, Field(min_length=1, max_length=4000)]
    next_step: Label
    signal: Literal["human_ack", "new_archive"]
    official_link_id: Label | None = None
    watch_dir: LocalPath | None = None


class Move(Payload):
    provider: Literal["chatgpt", "claude", "gemini"]
    watch_dir: LocalPath | None = None


class Action(Payload):
    revision: Annotated[int, Field(ge=1)]


class Simple(Action):
    action: Literal["resume", "cancel", "poll", "requested"]


class Confirm(Action):
    action: Literal["confirm"]
    file: LocalPath | None = None
    candidate: Label | None = None

    @model_validator(mode="after")
    def one_source(self):
        if self.file and self.candidate:
            raise ValueError("choose_one_file")
        return self


class Notes(Payload):
    instructions: Annotated[str, Field(max_length=16000)] = ""
    memory: Annotated[str, Field(max_length=16000)] = ""


class Review(Action):
    action: Literal["review_output"]
    selected_ids: Annotated[list[Label], Field(max_length=20000)]
    destination: LocalPath
    notes: Notes | None = None


class Publish(Action):
    action: Literal["confirm_output"]
    review_id: Annotated[str, Field(pattern="^[a-f0-9]{64}$")]


Commands = Annotated[Simple | Confirm | Review | Publish, Field(discriminator="action")]


class Inspect(Payload):
    action: Literal["index"]
    item_id: Label | None = None


class Reveal(Action):
    action: Literal["reveal"]


NativeCommands = Annotated[Confirm | Review | Publish | Inspect | Reveal, Field(discriminator="action")]


def human_turn_router(data_dir, require_token, grants, *, sensitive_path=None, approvals=None):
    """Mount with the core grants, _sensitive_path and the trusted native UI approval store."""
    if sensitive_path is None:
        def sensitive_path(_path):
            return True  # Unwired file policy grants no file access.
    turns = HumanTurns(data_dir, grants, sensitive_path)
    approvals = approvals if approvals is not None else HumanTurnApprovals()

    @asynccontextmanager
    async def lifespan(_app):
        stop = asyncio.Event()

        async def sweep():
            while not stop.is_set():
                await asyncio.to_thread(turns.purge_expired)
                try:
                    await asyncio.wait_for(stop.wait(), timeout=60)
                except asyncio.TimeoutError:
                    pass

        task = asyncio.create_task(sweep())
        try:
            yield
        finally:
            stop.set()
            await task

    router = APIRouter(prefix="/v1", dependencies=[Depends(require_token)], lifespan=lifespan)

    def call(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except KeyError as exc:
            raise HTTPException(404, "card_not_found") from exc
        except PermissionError as exc:
            reason = str(exc)
            detail = reason if reason in {"human_ui_required", "human_approval_required"} else "path_not_granted"
            raise HTTPException(403, detail) from exc
        except OSError as exc:
            raise HTTPException(409, "local_io_unavailable") from exc
        except ValueError as exc:
            reason = str(exc)
            status = 409 if reason in {"stale_card", "stale_candidate", "stale_review", "not_ready",
                                       "archive_changed", "output_conflict", "directory_changed", "file_changed"} else 422
            raise HTTPException(status, reason) from exc

    @router.post("/human-turns")
    def create(body: Recipe):
        return call(turns.create, **body.model_dump())

    @router.post("/ai-moves")
    def move(body: Move):
        return call(turns.create, recipe_id=f"{body.provider}-export", provider=body.provider,
                    instruction=GUIDES[body.provider],
                    official_link_id=f"{body.provider}_export", next_step="review", signal="new_archive",
                    watch_dir=body.watch_dir)

    @router.get("/human-turns")
    def pending():
        return call(turns.pending)

    @router.post("/human-turns/{ident}/native")
    def native(ident: str, body: NativeCommands, response: Response, x_turn_click: str = Header("")):
        command = body.model_dump(exclude_none=True, exclude_unset=True)
        call(consume_native_click, turns.database.parent, x_turn_click, ident, command)
        response.headers["Cache-Control"] = "no-store"
        return call(turns.perform, ident, **command)

    @router.get("/human-turns/{ident}")
    def get(ident: str):
        return call(turns.perform, ident)

    @router.post("/human-turns/{ident}/actions")
    def action(ident: str, body: Commands, x_turn_session: str = Header(""), x_turn_approval: str = Header("")):
        command = body.model_dump(exclude_none=True)
        if body.action in {"confirm", "confirm_output"}:
            call(approvals.consume, x_turn_session, x_turn_approval, ident, command)
        if body.action == "review_output":
            call(approvals.require_session, x_turn_session)
        return call(turns.perform, ident, **command)

    @router.get("/ai-moves/{ident}/review")
    def index(ident: str, response: Response, item_id: Label | None = None, x_turn_session: str = Header("")):
        call(approvals.require_session, x_turn_session)
        response.headers["Cache-Control"] = "no-store"
        return call(turns.perform, ident, "index", item_id=item_id)

    return router
