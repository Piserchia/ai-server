"""
The Project Desk's web surface: `/api/desk/*`, the app's files under `/desk`,
and the old dashboard at `/classic`.

Everything here is behind the same owner check as the rest of the dashboard
(`web._check_auth`, unchanged — `require_owner` delegates to it). The web
process only reads and writes Postgres and enqueues `pm` jobs: it never
reads a repository and never runs a model.

Errors are sentences the app shows as they are:
- 400 — the action cannot be done (`ActionRefused`)
- 404 — no such desk or card
- 409 — the Desk is switched off (`DESK_ENABLED=0`); reads still work
- 415 — a POST that is not `application/json` (the cross-site request guard)
- 503 — the desk tables are missing (migration 009 has not run)
"""

from __future__ import annotations

import functools
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Any, Awaitable, Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

from src.config import settings
from src.db import QUEUE_JOBS, redis
from src.desk import actions, rules, store, views
from src.desk.actions import ActionRefused, NotFound
from src.desk.config import DeskConfigError, DeskSpec, load_desks
from src.desk.store import LedgerUnavailable
from src.desk.tools import job_desk
from src.registry import models as models_registry
from src.runner import quota

_security = HTTPBasic(auto_error=False)

_LEDGER_MISSING = ("The Desk's tables are not there yet — the database migration "
                   "has not run.")
_DISABLED = "The Desk is switched off (DESK_ENABLED=0)."
_MEDIA_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}
_NO_CACHE = {"Cache-Control": "no-cache"}


def require_owner(
    request: Request,
    creds: Annotated[HTTPBasicCredentials | None, Depends(_security)] = None,
) -> None:
    """The dashboard's own owner check, unchanged: this only delegates. The
    import is inside the function because `web` imports this module."""
    from src.gateway import web
    web._check_auth(request, creds)


def require_enabled() -> None:
    if not settings.desk_enabled:
        raise HTTPException(status_code=409, detail=_DISABLED)


def require_json(request: Request) -> None:
    """Every Desk POST must be `application/json`, including the one with no
    fields. A page on another site can make a browser send a form or
    text/plain POST carrying the cached dashboard login; it cannot send JSON
    without a preflight this server never answers. So this is the Desk's
    cross-site request guard."""
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise HTTPException(status_code=415, detail="Send JSON.")


_WRITE = [Depends(require_json), Depends(require_enabled)]


router = APIRouter(dependencies=[Depends(require_owner)])


def _guard(fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    """Turn the Desk's own exceptions into HTTP errors with a plain sentence."""
    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return await fn(*args, **kwargs)
        except NotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ActionRefused as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except LedgerUnavailable as exc:
            raise HTTPException(status_code=503, detail=_LEDGER_MISSING) from exc
        except DeskConfigError as exc:
            raise HTTPException(status_code=500,
                                detail=f"desk.yml cannot be read: {exc}") from exc
    return wrapper


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _desk(desk_id: str) -> DeskSpec:
    desk = load_desks().get(desk_id)
    if desk is None:
        raise NotFound(f"There is no desk called `{desk_id}`.")
    return desk


# ── Reads ───────────────────────────────────────────────────────────────────


async def _fleet(now: datetime) -> dict[str, Any]:
    paused, paused_until, _reason = await quota.is_paused()
    gpt_paused, _until, _why = await quota.is_provider_paused("codex")
    return views.build_fleet(
        paused=bool(paused), paused_until=paused_until,
        queue_depth=int(await redis.llen(QUEUE_JOBS)),
        providers_enabled=models_registry.enabled_providers(),
        gpt_paused=bool(gpt_paused),
        overhead_usd=await store.desk_overhead_usd(now - timedelta(days=7)),
        budget_usd=settings.desk_weekly_budget_usd,
        desk_enabled=settings.desk_enabled,
        work_week_usd=await store.desk_work_usd(now - timedelta(days=7)),
    )


@router.get("/api/desk/fleet")
@_guard
async def fleet() -> dict:
    return await _fleet(_now())


@router.get("/api/desk/home")
@_guard
async def home() -> dict:
    now = _now()
    return views.build_home(
        desks=load_desks(),
        managers=await store.list_managers(),
        needs_you=await store.list_items(kinds=["owner_action"], open_only=True, limit=500),
        suggestions=await store.list_items(kinds=["proposal"], open_only=True, limit=100),
        counts=await store.counts_by_desk(now - timedelta(days=7)),
        fleet=await _fleet(now),
        now=now,
    )


@router.get("/api/desk/projects/{desk_id}")
@_guard
async def project(desk_id: str) -> dict:
    desk = _desk(desk_id)
    desks = load_desks()
    now = _now()
    recent = await store.recent_jobs(now - timedelta(days=7))
    return views.build_project(
        desk=desk,
        manager=await store.current_manager(desk_id),
        items=await store.list_items(desk_id=desk_id, open_only=True, limit=300),
        deliveries=await store.list_deliveries(
            desk_id=desk_id, since=now - timedelta(days=30), limit=50),
        messages=await store.list_messages(desk_id, limit=100),
        commits=await store.list_commits(desk_id, since=now - timedelta(days=30), limit=30),
        jobs=[j for j in recent if job_desk(j, desks) == desk_id][:30],
        problems=await store.list_events(
            desk_id, "collector_problem", now - timedelta(hours=24), limit=20),
        pm_busy=bool(await store.pm_jobs_in_flight(desk_id)),
        now=now,
    )


@router.get("/api/desk/projects/{desk_id}/messages")
@_guard
async def messages(desk_id: str, before: datetime | None = None) -> dict:
    _desk(desk_id)
    rows = await store.list_messages(desk_id, limit=100, before=before)
    return {"messages": [views.message_out(m) for m in rows],
            "pm_busy": bool(await store.pm_jobs_in_flight(desk_id))}


@router.get("/api/desk/items/{item_id}")
@_guard
async def item(item_id: str) -> dict:
    try:
        key = uuid.UUID(item_id)
    except ValueError:
        raise NotFound("There is no such card.") from None
    row = await store.get_item(key)
    if row is None:
        raise NotFound("There is no such card.")
    now = _now()
    siblings = await store.list_items(desk_id=row.desk_id, open_only=True, limit=300)
    shown: list[dict[str, Any]] = []
    spend = None
    if row.kind == "request":
        order_rows = await store.list_orders(item_id=row.id)
        if order_rows:
            jobs = await store.get_jobs(
                [e.get("job") for o in order_rows for e in (o.job_ids or []) if e.get("job")])
            for number, order in enumerate(order_rows, 1):
                workers = [str(e.get("job")) for e in (order.job_ids or [])
                           if e.get("role") == "worker"]
                commits = await store.commits_for_order(row.desk_id, order.id, workers)
                shown.append(views.order_out(order, jobs, commits[:8], now, sequence=number))
            spend = {"usd_list": round(await store.worker_spend_usd(row.id), 2),
                     "limit_usd": float(row.spend_ok_usd or settings.desk_request_pause_usd)}
    return views.build_item(
        item=row, desk=load_desks().get(row.desk_id),
        waiting_on=[i for i in siblings if i.parent_id == row.id], now=now,
        orders=shown, spend=spend)


@router.get("/api/desk/deliveries")
@_guard
async def deliveries(desk: str | None = None,
                     days: Annotated[int, Query(ge=1, le=365)] = 30) -> list[dict]:
    if desk is not None:
        _desk(desk)
    now = _now()
    rows = await store.list_deliveries(desk_id=desk, since=now - timedelta(days=days),
                                       limit=200)
    return [views.delivery_card(d, now) for d in rows]


# ── Writes ──────────────────────────────────────────────────────────────────


class MessageIn(BaseModel):
    body: str = Field(max_length=rules.MAX_BODY * 2)


class FeedbackIn(BaseModel):
    value: int
    note: str | None = Field(default=None, max_length=2000)


class ActionIn(BaseModel):
    action: str = Field(max_length=32)
    answer: str | None = Field(default=None, max_length=rules.MAX_BODY * 2)
    days: int | None = None


@router.post("/api/desk/projects/{desk_id}/messages", dependencies=_WRITE)
@_guard
async def post_message(desk_id: str, req: MessageIn) -> dict:
    message = await actions.post_owner_message(desk_id, req.body)
    return {"message": views.message_out(message),
            "pm_busy": bool(await store.pm_jobs_in_flight(desk_id))}


@router.post("/api/desk/projects/{desk_id}/manager/intake", dependencies=_WRITE)
@_guard
async def intake(desk_id: str) -> dict:
    job = await actions.request_intake(desk_id)
    manager = await store.current_manager(desk_id)
    if job is None:
        raise ActionRefused("The manager could not be woken.")
    return {"job_id": str(job.id), "manager": manager.name if manager else None}


@router.post("/api/desk/projects/{desk_id}/manager/resort", dependencies=_WRITE)
@_guard
async def resort(desk_id: str) -> dict:
    """The owner asks this desk's manager to re-sort its open cards into "only
    you", "decide" and "I can do this"."""
    job = await actions.request_resort(desk_id)
    manager = await store.current_manager(desk_id)
    if job is None:
        raise ActionRefused("The manager could not be woken.")
    return {"job_id": str(job.id), "manager": manager.name if manager else None}


@router.post("/api/desk/items/{item_id}/actions", dependencies=_WRITE)
@_guard
async def item_action(item_id: str, req: ActionIn) -> dict:
    row = await actions.item_action(item_id, req.action, answer=req.answer, days=req.days)
    out: dict = {"card": views.card(row, _now())}
    if req.action == "approve" and row.kind == "proposal":
        # The page must not say "is on it" of a manager that is paused or past
        # its daily wakes: the yes is stored and read at its next wake.
        out["manager"] = await actions.manager_awake(row.desk_id)
    return out


@router.post("/api/desk/deliveries/{delivery_id}/feedback", dependencies=_WRITE)
@_guard
async def delivery_feedback(delivery_id: str, req: FeedbackIn) -> dict:
    row = await actions.delivery_feedback(delivery_id, req.value, req.note)
    return {"delivery": views.delivery_card(row, _now())}


# ── The app's files ─────────────────────────────────────────────────────────


def app_dir() -> Path:
    return settings.server_root / "desk_app"


def safe_app_path(rel: str) -> Path | None:
    """The file `rel` names inside the app directory, or None. Refuses
    anything that is not a plain relative path to an existing file of an
    allowed type that still lives inside the directory once links are
    resolved."""
    if not rel or "\x00" in rel or "\\" in rel or rel.startswith("/"):
        return None
    parts = rel.split("/")
    if any(p in ("", ".", "..") or p.startswith(".") for p in parts):
        return None
    base = app_dir().resolve()
    candidate = base.joinpath(*parts)
    if candidate.suffix.lower() not in _MEDIA_TYPES:
        return None
    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not resolved.is_file() or not resolved.is_relative_to(base):
        return None
    return candidate


def _serve(rel: str) -> FileResponse:
    path = safe_app_path(rel)
    if path is None:
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(path, media_type=_MEDIA_TYPES[path.suffix.lower()], headers=_NO_CACHE)


@router.get("/desk", include_in_schema=False)
async def desk_shell() -> FileResponse:
    return _serve("index.html")


@router.get("/desk/", include_in_schema=False)
async def desk_shell_slash() -> FileResponse:
    return _serve("index.html")


@router.get("/desk/{path:path}", include_in_schema=False)
async def desk_file(path: str) -> FileResponse:
    return _serve(path)


@router.get("/classic", response_class=HTMLResponse, include_in_schema=False)
async def classic() -> str:
    """The pre-Desk dashboard (jobs, projects, schedules), kept reachable."""
    from src.gateway import web
    return web._INDEX_HTML
