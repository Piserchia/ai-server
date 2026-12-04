"""
The Project Desk ledger: every SQL statement against the `desk_*` tables,
and the few read-only queries the Desk makes against `jobs`.

Nothing else in the codebase writes these tables. Callers pass plain dicts
that have already been validated (src/desk/rules.py); this module only
whitelists column names, stamps timestamps and talks to Postgres. Each
function opens its own session and returns detached rows.

Every function raises `LedgerUnavailable` when the tables are not there
(code deployed before migration 009 ran): the tick idles and the API answers
503 instead of either one crashing.
"""

from __future__ import annotations

import functools
import uuid
from datetime import datetime
from typing import Any, Awaitable, Callable, Sequence, TypeVar

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError, IntegrityError

from src.db import async_session
from src.desk import rules
from src.models import (
    DeskCommit,
    DeskDelivery,
    DeskEvent,
    DeskItem,
    DeskManager,
    DeskMessage,
    Job,
    JobStatus,
    utcnow,
)

T = TypeVar("T")

_UNDEFINED_TABLE = "42P01"      # Postgres SQLSTATE for "relation does not exist"

# Columns a caller may set. Identity, desk and timestamps are the store's.
_ITEM_FIELDS = frozenset({
    "title", "body", "status", "blocked_on", "blocked_reason", "acceptance", "plan",
    "steps", "question", "answer", "why", "unblocks", "effort", "severity", "source",
    "source_ref", "parent_id", "check_note", "checked_at", "unproductive_wakes",
    "next_wake_at", "snoozed_until",
})
_MANAGER_FIELDS = frozenset({
    "name", "persona", "model", "status", "brief", "playbook", "fired_at", "fire_reason",
    "last_intake_at", "last_standup_at", "last_retro_at", "failed_streak",
})
_DELIVERY_FIELDS = frozenset({
    "item_id", "what", "why", "why_source", "evidence", "lanes", "source", "live",
    "cost_usd_list", "dedupe_key", "delivered_at",
})
_COMMIT_FIELDS = ("desk_id", "repo", "sha", "author", "subject", "body", "committed_at",
                  "job_id", "order_id")


class LedgerUnavailable(RuntimeError):
    """The desk tables are missing — migration 009 has not run on this database."""


def _is_missing_table(exc: BaseException) -> bool:
    seen: BaseException | None = getattr(exc, "orig", None)
    for _ in range(4):                       # orig → driver adapter → asyncpg error
        if seen is None:
            return False
        if _UNDEFINED_TABLE in (getattr(seen, "sqlstate", None), getattr(seen, "pgcode", None)):
            return True
        seen = seen.__cause__
    return False


def _ledger(fn: Callable[..., Awaitable[T]]) -> Callable[..., Awaitable[T]]:
    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> T:
        try:
            return await fn(*args, **kwargs)
        except DBAPIError as exc:
            if _is_missing_table(exc):
                raise LedgerUnavailable(
                    "desk ledger tables are missing — migration 009 has not run") from exc
            raise
    return wrapper


def _uuid(value: Any) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


# ── Events ──────────────────────────────────────────────────────────────────


@_ledger
async def log_event(desk_id: str | None, actor: str, event: str, *, item_id: Any = None,
                    order_id: Any = None, job_id: Any = None,
                    data: dict | None = None) -> None:
    async with async_session() as s:
        s.add(DeskEvent(desk_id=desk_id, actor=actor[:48], event=event[:48],
                        item_id=item_id, order_id=order_id, job_id=job_id, data=data))
        await s.commit()


@_ledger
async def count_events(desk_id: str, event: str, since: datetime) -> int:
    async with async_session() as s:
        result = await s.execute(
            select(func.count()).select_from(DeskEvent)
            .where(DeskEvent.desk_id == desk_id, DeskEvent.event == event,
                   DeskEvent.created_at >= since))
        return int(result.scalar() or 0)


@_ledger
async def list_events(desk_id: str, event: str, since: datetime,
                      limit: int = 20) -> list[DeskEvent]:
    """This desk's events of one kind since `since`, newest first."""
    async with async_session() as s:
        return list((await s.execute(
            select(DeskEvent)
            .where(DeskEvent.desk_id == desk_id, DeskEvent.event == event,
                   DeskEvent.created_at >= since)
            .order_by(DeskEvent.created_at.desc()).limit(limit))).scalars())


@_ledger
async def event_job_ids(desk_id: str, event: str, since: datetime) -> set[uuid.UUID]:
    async with async_session() as s:
        result = await s.execute(
            select(DeskEvent.job_id)
            .where(DeskEvent.desk_id == desk_id, DeskEvent.event == event,
                   DeskEvent.created_at >= since, DeskEvent.job_id.is_not(None)))
        return {row[0] for row in result.all()}


@_ledger
async def alerted_item_ids(item_ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
    """Which of these cards have already had their urgent alert sent (an
    `ALERT_EVENT` row exists, however old)."""
    ids = list(item_ids)
    if not ids:
        return set()
    async with async_session() as s:
        result = await s.execute(
            select(DeskEvent.item_id)
            .where(DeskEvent.event == rules.ALERT_EVENT, DeskEvent.item_id.in_(ids)))
        return {row[0] for row in result.all()}


# ── Managers ────────────────────────────────────────────────────────────────


@_ledger
async def current_manager(desk_id: str) -> DeskManager | None:
    """The desk's PM today (active or paused), or None."""
    async with async_session() as s:
        result = await s.execute(
            select(DeskManager)
            .where(DeskManager.desk_id == desk_id,
                   DeskManager.status.in_(("active", "paused")))
            .limit(1))
        return result.scalars().first()


@_ledger
async def list_managers(include_fired: bool = False) -> list[DeskManager]:
    stmt = select(DeskManager).order_by(DeskManager.desk_id, DeskManager.generation)
    if not include_fired:
        stmt = stmt.where(DeskManager.status.in_(("active", "paused")))
    async with async_session() as s:
        return list((await s.execute(stmt)).scalars())


@_ledger
async def hire_manager(desk_id: str, name: str, persona: str, *, generation: int = 1,
                       model: str | None = None) -> DeskManager:
    """Insert a new current PM. Raises IntegrityError while the desk still has
    one (the partial unique index is the guard, not a read-then-write)."""
    manager = DeskManager(desk_id=desk_id, name=name, persona=persona,
                          generation=generation, model=model, status="active")
    async with async_session() as s:
        s.add(manager)
        await s.commit()
        await s.refresh(manager)
    return manager


@_ledger
async def update_manager(manager_id: Any, **fields: Any) -> None:
    values = {k: v for k, v in fields.items() if k in _MANAGER_FIELDS}
    if not values:
        return
    async with async_session() as s:
        await s.execute(update(DeskManager).where(DeskManager.id == _uuid(manager_id))
                        .values(**values))
        await s.commit()


# ── Items ───────────────────────────────────────────────────────────────────


def _item_values(fields: dict) -> dict:
    return {k: v for k, v in fields.items() if k in _ITEM_FIELDS}


@_ledger
async def create_item(desk_id: str, kind: str, fields: dict, *, created_by: str) -> DeskItem:
    values = _item_values(fields)
    values.setdefault("status", rules.default_status(kind))
    item = DeskItem(desk_id=desk_id, kind=kind, created_by=created_by[:48], **values)
    if not rules.is_open(item.status):
        item.closed_at = utcnow()
    async with async_session() as s:
        s.add(item)
        await s.commit()
        await s.refresh(item)
    return item


async def _open_by_source(s, desk_id: str, source_ref: str) -> DeskItem | None:
    result = await s.execute(
        select(DeskItem)
        .where(DeskItem.desk_id == desk_id, DeskItem.source_ref == source_ref,
               DeskItem.status.not_in(rules.TERMINAL_STATUSES))
        .limit(1))
    return result.scalars().first()


@_ledger
async def open_item_by_source(desk_id: str, source_ref: str) -> DeskItem | None:
    """The OPEN card this desk has for `source_ref`, if any — what an upsert
    with that source would update."""
    async with async_session() as s:
        return await _open_by_source(s, desk_id, source_ref)


@_ledger
async def upsert_item_by_source(desk_id: str, kind: str, fields: dict, *,
                                created_by: str) -> tuple[DeskItem, bool]:
    """Create the card, or update the OPEN card this desk already has for the
    same `source_ref` (re-running intake must not duplicate a card). Returns
    (row, created). A closed card with that source does not match: the thing
    came back, so it is a new card."""
    source_ref = fields.get("source_ref")
    if not source_ref:
        return await create_item(desk_id, kind, fields, created_by=created_by), True
    async with async_session() as s:
        existing = await _open_by_source(s, desk_id, source_ref)
    if existing is None:
        try:
            return await create_item(desk_id, kind, fields, created_by=created_by), True
        except IntegrityError:
            # Lost a race with another writer on the partial unique index.
            async with async_session() as s:
                existing = await _open_by_source(s, desk_id, source_ref)
            if existing is None:
                raise
    updated = await update_item(existing.id, fields, touch_as_of=True)
    return (updated or existing), False


@_ledger
async def update_item(item_id: Any, fields: dict, *,
                      touch_as_of: bool = False) -> DeskItem | None:
    values = _item_values(fields)
    now = utcnow()
    values["updated_at"] = now
    if touch_as_of:
        values["as_of"] = now
    if "status" in values:
        values["closed_at"] = None if rules.is_open(values["status"]) else now
    async with async_session() as s:
        result = await s.execute(
            update(DeskItem).where(DeskItem.id == _uuid(item_id)).values(**values))
        await s.commit()
        if getattr(result, "rowcount", 0) == 0:
            return None
        return await s.get(DeskItem, _uuid(item_id))


@_ledger
async def get_item(item_id: Any) -> DeskItem | None:
    async with async_session() as s:
        return await s.get(DeskItem, _uuid(item_id))


@_ledger
async def list_items(*, desk_id: str | None = None, kinds: Sequence[str] | None = None,
                     open_only: bool = True, limit: int = 200) -> list[DeskItem]:
    stmt = select(DeskItem).order_by(DeskItem.created_at.desc()).limit(limit)
    if desk_id is not None:
        stmt = stmt.where(DeskItem.desk_id == desk_id)
    if kinds:
        stmt = stmt.where(DeskItem.kind.in_(tuple(kinds)))
    if open_only:
        stmt = stmt.where(DeskItem.status.not_in(rules.TERMINAL_STATUSES))
    async with async_session() as s:
        return list((await s.execute(stmt)).scalars())


@_ledger
async def set_check_notes(notes: Sequence[tuple[Any, str]], now: datetime) -> None:
    if not notes:
        return
    async with async_session() as s:
        for item_id, note in notes:
            await s.execute(update(DeskItem).where(DeskItem.id == _uuid(item_id))
                            .values(check_note=note, checked_at=now))
        await s.commit()


# ── Messages ────────────────────────────────────────────────────────────────


@_ledger
async def add_message(desk_id: str, author: str, body: str, *, manager_id: Any = None,
                      item_id: Any = None, job_id: Any = None) -> DeskMessage:
    message = DeskMessage(desk_id=desk_id, author=author, body=body, manager_id=manager_id,
                          item_id=item_id, job_id=job_id)
    async with async_session() as s:
        s.add(message)
        await s.commit()
        await s.refresh(message)
    return message


@_ledger
async def list_messages(desk_id: str, *, limit: int = 100,
                        before: datetime | None = None) -> list[DeskMessage]:
    """The newest `limit` messages (older than `before` when given), oldest first."""
    stmt = (select(DeskMessage).where(DeskMessage.desk_id == desk_id)
            .order_by(DeskMessage.created_at.desc()).limit(limit))
    if before is not None:
        stmt = stmt.where(DeskMessage.created_at < before)
    async with async_session() as s:
        rows = list((await s.execute(stmt)).scalars())
    rows.reverse()
    return rows


@_ledger
async def get_messages(message_ids: Sequence[Any]) -> list[DeskMessage]:
    ids = [_uuid(m) for m in message_ids]
    if not ids:
        return []
    async with async_session() as s:
        return list((await s.execute(
            select(DeskMessage).where(DeskMessage.id.in_(ids)))).scalars())


@_ledger
async def unanswered_owner_messages(desk_id: str | None = None) -> list[DeskMessage]:
    stmt = (select(DeskMessage)
            .where(DeskMessage.author == "owner", DeskMessage.answered_at.is_(None))
            .order_by(DeskMessage.created_at))
    if desk_id is not None:
        stmt = stmt.where(DeskMessage.desk_id == desk_id)
    async with async_session() as s:
        return list((await s.execute(stmt)).scalars())


@_ledger
async def mark_answered(message_ids: Sequence[Any], now: datetime) -> int:
    ids = [_uuid(m) for m in message_ids]
    if not ids:
        return 0
    async with async_session() as s:
        result = await s.execute(
            update(DeskMessage)
            .where(DeskMessage.id.in_(ids), DeskMessage.author == "owner",
                   DeskMessage.answered_at.is_(None))
            .values(answered_at=now))
        await s.commit()
        return int(getattr(result, "rowcount", 0) or 0)


@_ledger
async def bump_wake_attempts(message_ids: Sequence[Any]) -> None:
    ids = [_uuid(m) for m in message_ids]
    if not ids:
        return
    async with async_session() as s:
        await s.execute(update(DeskMessage).where(DeskMessage.id.in_(ids))
                        .values(wake_attempts=DeskMessage.wake_attempts + 1))
        await s.commit()


# ── Deliveries ──────────────────────────────────────────────────────────────


@_ledger
async def add_delivery(desk_id: str, fields: dict) -> tuple[DeskDelivery, bool]:
    """Record something that shipped. With a `dedupe_key` (a head commit sha,
    say) a second record for the same desk returns the first: (row, False)."""
    values = {k: v for k, v in fields.items() if k in _DELIVERY_FIELDS}
    key = values.get("dedupe_key")
    async with async_session() as s:
        if key:
            existing = (await s.execute(
                select(DeskDelivery)
                .where(DeskDelivery.desk_id == desk_id, DeskDelivery.dedupe_key == key)
                .limit(1))).scalars().first()
            if existing is not None:
                return existing, False
        delivery = DeskDelivery(desk_id=desk_id, **values)
        s.add(delivery)
        await s.commit()
        await s.refresh(delivery)
    return delivery, True


@_ledger
async def get_delivery(delivery_id: Any) -> DeskDelivery | None:
    async with async_session() as s:
        return await s.get(DeskDelivery, _uuid(delivery_id))


@_ledger
async def list_deliveries(*, desk_id: str | None = None, since: datetime | None = None,
                          limit: int = 50) -> list[DeskDelivery]:
    stmt = select(DeskDelivery).order_by(DeskDelivery.delivered_at.desc()).limit(limit)
    if desk_id is not None:
        stmt = stmt.where(DeskDelivery.desk_id == desk_id)
    if since is not None:
        stmt = stmt.where(DeskDelivery.delivered_at >= since)
    async with async_session() as s:
        return list((await s.execute(stmt)).scalars())


# ── Commits ─────────────────────────────────────────────────────────────────


@_ledger
async def add_commits(rows: Sequence[dict]) -> int:
    """Insert commits the ledger has not seen. Returns how many were new."""
    if not rows:
        return 0
    values = [{"id": uuid.uuid4(), **{k: row.get(k) for k in _COMMIT_FIELDS}} for row in rows]
    stmt = (pg_insert(DeskCommit).values(values)
            .on_conflict_do_nothing(index_elements=["repo", "sha"])
            .returning(DeskCommit.id))
    async with async_session() as s:
        result = await s.execute(stmt)
        inserted = len(result.all())
        await s.commit()
    return inserted


@_ledger
async def list_commits(desk_id: str, *, since: datetime | None = None,
                       limit: int = 50) -> list[DeskCommit]:
    stmt = (select(DeskCommit).where(DeskCommit.desk_id == desk_id)
            .order_by(DeskCommit.committed_at.desc()).limit(limit))
    if since is not None:
        stmt = stmt.where(DeskCommit.committed_at >= since)
    async with async_session() as s:
        return list((await s.execute(stmt)).scalars())


@_ledger
async def commit_date(desk_id: str, sha: str) -> datetime | None:
    """When this desk's collected commit `sha` was made; `sha` may be a prefix
    of seven or more hex characters (the newest match wins). None when the
    ledger has no such commit or `sha` is not one."""
    sha = (sha or "").strip().lower()
    if not rules.SHA_PREFIX.fullmatch(sha):
        return None
    async with async_session() as s:
        return (await s.execute(
            select(func.max(DeskCommit.committed_at))
            .where(DeskCommit.desk_id == desk_id, DeskCommit.sha.startswith(sha, autoescape=True))
        )).scalar()


@_ledger
async def last_commit_at(desk_id: str) -> datetime | None:
    async with async_session() as s:
        return (await s.execute(
            select(func.max(DeskCommit.committed_at))
            .where(DeskCommit.desk_id == desk_id))).scalar()


# ── Jobs (read-only) ────────────────────────────────────────────────────────


def _job_desk_id(job: Job) -> str | None:
    """The desk a job belongs to — only for jobs the Desk itself created
    (`rules.is_desk_job`); a `desk` payload on any other job is ignored."""
    if not rules.is_desk_job(job.payload, job.created_by):
        return None
    return job.payload["desk"].get("desk_id")


@_ledger
async def recent_jobs(since: datetime, limit: int = 500) -> list[Job]:
    """Jobs created since `since`, newest first. The caller sorts them into
    desks with `config.desk_for_job` (project slug, skill prefix, else
    platform — a rule SQL cannot express)."""
    async with async_session() as s:
        return list((await s.execute(
            select(Job).where(Job.created_at >= since)
            .order_by(Job.created_at.desc()).limit(limit))).scalars())


@_ledger
async def pm_jobs_in_flight(desk_id: str) -> list[Job]:
    """This desk's `pm` jobs that are queued or running."""
    async with async_session() as s:
        rows = list((await s.execute(
            select(Job).where(
                Job.kind.in_(rules.DESK_KINDS),
                Job.created_by == rules.DESK_CREATED_BY,
                Job.status.in_((JobStatus.queued.value, JobStatus.running.value)))
            .order_by(Job.created_at))).scalars())
    return [j for j in rows if _job_desk_id(j) == desk_id]


@_ledger
async def latest_pm_jobs(desk_id: str, since: datetime) -> list[Job]:
    """This desk's `pm` jobs that FINISHED since `since`, oldest first. By
    completion time, not creation: a job can wait days in the queue behind a
    quota pause and must still be seen when it ends."""
    async with async_session() as s:
        rows = list((await s.execute(
            select(Job).where(
                Job.kind.in_(rules.DESK_KINDS),
                Job.created_by == rules.DESK_CREATED_BY,
                Job.completed_at >= since,
                Job.status.in_((JobStatus.completed.value, JobStatus.failed.value)))
            .order_by(Job.completed_at, Job.created_at))).scalars())
    return [j for j in rows if _job_desk_id(j) == desk_id]


@_ledger
async def desk_overhead_usd(since: datetime) -> float:
    """List-equivalent cost of the project office's own sessions since `since`."""
    async with async_session() as s:
        total = (await s.execute(
            select(func.coalesce(func.sum(Job.cost_usd_list), 0))
            .where(Job.kind.in_(rules.DESK_KINDS),
                   Job.created_by == rules.DESK_CREATED_BY,
                   Job.created_at >= since))).scalar()
    return float(total or 0)


# ── Roll-ups ────────────────────────────────────────────────────────────────


@_ledger
async def counts_by_desk(since: datetime) -> dict[str, dict[str, Any]]:
    """Per desk: cards working, cards blocked, deliveries since `since`, and
    when the desk last shipped anything. Desks with nothing are absent."""
    async with async_session() as s:
        cards = (await s.execute(
            select(DeskItem.desk_id, DeskItem.kind, DeskItem.status)
            .where(DeskItem.kind.in_(("request", "workstream")),
                   DeskItem.status.not_in(rules.TERMINAL_STATUSES)))).all()
        shipped = (await s.execute(
            select(DeskDelivery.desk_id, func.count())
            .where(DeskDelivery.delivered_at >= since)
            .group_by(DeskDelivery.desk_id))).all()
        last = (await s.execute(
            select(DeskDelivery.desk_id, func.max(DeskDelivery.delivered_at))
            .group_by(DeskDelivery.desk_id))).all()
    out: dict[str, dict[str, Any]] = {}

    def row(desk_id: str) -> dict[str, Any]:
        return out.setdefault(desk_id, {"working": 0, "blocked": 0, "shipped": 0,
                                        "last_shipped_at": None})

    for desk_id, kind, status in cards:
        column = rules.board_column(_Card(kind, status))
        if column:
            row(desk_id)[column] += 1
    for desk_id, n in shipped:
        row(desk_id)["shipped"] = int(n)
    for desk_id, when in last:
        row(desk_id)["last_shipped_at"] = when
    return out


class _Card:
    """The two attributes `rules.board_column` reads, for a (kind, status) row."""

    __slots__ = ("kind", "status")

    def __init__(self, kind: str, status: str) -> None:
        self.kind = kind
        self.status = status
