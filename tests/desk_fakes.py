"""An in-memory stand-in for `src.desk.store`, for tests of the code above it
(actions, tools, tick, API). The real store is exercised against Postgres in
tests/test_desk_store_pg.py; tests/test_desk_fakes.py keeps this fake's
function signatures equal to the real ones.

Rows are SimpleNamespace objects with the ORM attribute names.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Sequence

from src.desk import rules
from src.desk.store import LedgerUnavailable


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid(value: Any) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


class FakeSession:
    """Just enough of AsyncSession for code that inserts a Job row."""

    def __init__(self, store: "FakeStore") -> None:
        self._store = store

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def add(self, row) -> None:
        if getattr(row, "id", None) is None:
            row.id = uuid.uuid4()
        if getattr(row, "created_at", None) is None:
            row.created_at = _now()
        self._store.jobs.append(row)

    async def get(self, model, key):
        return next((j for j in self._store.jobs if j.id == key), None)

    async def commit(self) -> None:
        return None

    async def refresh(self, row) -> None:
        return None


class FakeStore:
    LedgerUnavailable = LedgerUnavailable

    def __init__(self) -> None:
        self.managers: list[SimpleNamespace] = []
        self.items: list[SimpleNamespace] = []
        self.messages: list[SimpleNamespace] = []
        self.deliveries: list[SimpleNamespace] = []
        self.commits: list[SimpleNamespace] = []
        self.events: list[SimpleNamespace] = []
        self.jobs: list[Any] = []
        self.down = False            # True → every call raises LedgerUnavailable

    # ── test helpers ────────────────────────────────────────────────────────
    def session_factory(self):
        return lambda: FakeSession(self)

    def _check(self) -> None:
        if self.down:
            raise LedgerUnavailable("desk ledger tables are missing — migration 009 has not run")

    def event_names(self, desk_id: str | None = None) -> list[str]:
        return [e.event for e in self.events if desk_id is None or e.desk_id == desk_id]

    def add_job(self, **over) -> SimpleNamespace:
        base = dict(id=uuid.uuid4(), kind="pm", status="queued", description="d",
                    payload={"desk": {"role": "pm", "desk_id": "atlas", "mode": "respond"}},
                    created_at=_now(), started_at=None, completed_at=None, created_by="desk",
                    cost_usd_list=None, result=None, error_message=None,
                    resolved_provider=None, resolved_model=None, model_served=None,
                    terminal_reason=None)
        base.update(over)
        job = SimpleNamespace(**base)
        self.jobs.append(job)
        return job

    # ── events ──────────────────────────────────────────────────────────────
    async def log_event(self, desk_id, actor, event, *, item_id=None, order_id=None,
                        job_id=None, data=None) -> None:
        self._check()
        self.events.append(SimpleNamespace(
            id=uuid.uuid4(), desk_id=desk_id, actor=actor, event=event, item_id=item_id,
            order_id=order_id, job_id=job_id, data=data, created_at=_now()))

    async def count_events(self, desk_id, event, since) -> int:
        self._check()
        return sum(1 for e in self.events
                   if e.desk_id == desk_id and e.event == event and e.created_at >= since)

    async def list_events(self, desk_id, event, since, limit=20):
        self._check()
        rows = [e for e in self.events
                if e.desk_id == desk_id and e.event == event and e.created_at >= since]
        return sorted(rows, key=lambda e: e.created_at, reverse=True)[:limit]

    async def event_job_ids(self, desk_id, event, since) -> set:
        self._check()
        return {e.job_id for e in self.events
                if e.desk_id == desk_id and e.event == event and e.created_at >= since
                and e.job_id is not None}

    async def alerted_item_ids(self, item_ids) -> set:
        self._check()
        wanted = set(item_ids)
        return {e.item_id for e in self.events
                if e.event == rules.ALERT_EVENT and e.item_id in wanted}

    # ── managers ────────────────────────────────────────────────────────────
    async def current_manager(self, desk_id):
        self._check()
        return next((m for m in self.managers
                     if m.desk_id == desk_id and m.status in ("active", "paused")), None)

    async def list_managers(self, include_fired=False):
        self._check()
        rows = [m for m in self.managers if include_fired or m.status in ("active", "paused")]
        return sorted(rows, key=lambda m: (m.desk_id, m.generation))

    async def hire_manager(self, desk_id, name, persona, *, generation=1, model=None):
        self._check()
        if await self.current_manager(desk_id) is not None:
            from sqlalchemy.exc import IntegrityError
            raise IntegrityError("INSERT desk_managers", {}, Exception("uq_desk_managers_current"))
        manager = SimpleNamespace(
            id=uuid.uuid4(), desk_id=desk_id, name=name, persona=persona,
            generation=generation, model=model, status="active", brief=None, playbook=None,
            hired_at=_now(), fired_at=None, fire_reason=None, last_intake_at=None,
            last_standup_at=None, last_retro_at=None, failed_streak=0)
        self.managers.append(manager)
        return manager

    async def update_manager(self, manager_id, **fields) -> None:
        self._check()
        for m in self.managers:
            if m.id == _uuid(manager_id):
                for k, v in fields.items():
                    setattr(m, k, v)

    # ── items ───────────────────────────────────────────────────────────────
    async def create_item(self, desk_id, kind, fields, *, created_by):
        self._check()
        now = _now()
        base = dict(
            id=uuid.uuid4(), desk_id=desk_id, kind=kind, title=None, body=None,
            status=rules.default_status(kind), blocked_on=None, blocked_reason=None,
            acceptance=None, plan=None, steps=None, question=None, answer=None, why=None,
            unblocks=None, effort=None, severity="normal", source="pm", source_ref=None,
            parent_id=None, check_note=None, checked_at=None, unproductive_wakes=0,
            next_wake_at=None, snoozed_until=None, as_of=now, created_by=created_by,
            created_at=now, updated_at=now, closed_at=None)
        base.update({k: v for k, v in fields.items() if k in base and k not in (
            "id", "desk_id", "kind", "created_by", "created_at", "updated_at", "as_of",
            "closed_at")})
        item = SimpleNamespace(**base)
        if not rules.is_open(item.status):
            item.closed_at = now
        self.items.append(item)
        return item

    async def open_item_by_source(self, desk_id, source_ref):
        self._check()
        return next((i for i in self.items if source_ref and i.desk_id == desk_id
                     and i.source_ref == source_ref and rules.is_open(i.status)), None)

    async def upsert_item_by_source(self, desk_id, kind, fields, *, created_by):
        self._check()
        ref = fields.get("source_ref")
        existing = await self.open_item_by_source(desk_id, ref)
        if existing is None:
            return await self.create_item(desk_id, kind, fields, created_by=created_by), True
        return await self.update_item(existing.id, fields, touch_as_of=True), False

    async def update_item(self, item_id, fields, *, touch_as_of=False):
        self._check()
        item = await self.get_item(item_id)
        if item is None:
            return None
        now = _now()
        for k, v in fields.items():
            if hasattr(item, k) and k not in ("id", "desk_id", "kind", "created_at"):
                setattr(item, k, v)
        item.updated_at = now
        if touch_as_of:
            item.as_of = now
        if "status" in fields:
            item.closed_at = None if rules.is_open(item.status) else now
        return item

    async def get_item(self, item_id):
        self._check()
        return next((i for i in self.items if i.id == _uuid(item_id)), None)

    async def list_items(self, *, desk_id=None, kinds=None, open_only=True, limit=200):
        self._check()
        rows = [i for i in self.items
                if (desk_id is None or i.desk_id == desk_id)
                and (not kinds or i.kind in kinds)
                and (not open_only or rules.is_open(i.status))]
        return sorted(rows, key=lambda i: i.created_at, reverse=True)[:limit]

    async def set_check_notes(self, notes, now) -> None:
        self._check()
        for item_id, note in notes:
            item = await self.get_item(item_id)
            if item is not None:
                item.check_note, item.checked_at = note, now

    # ── messages ────────────────────────────────────────────────────────────
    async def add_message(self, desk_id, author, body, *, manager_id=None, item_id=None,
                          job_id=None):
        self._check()
        message = SimpleNamespace(
            id=uuid.uuid4(), desk_id=desk_id, author=author, body=body,
            manager_id=manager_id, item_id=item_id, job_id=job_id, answered_at=None,
            wake_attempts=0, created_at=_now())
        self.messages.append(message)
        return message

    async def list_messages(self, desk_id, *, limit=100, before=None):
        self._check()
        rows = [m for m in self.messages if m.desk_id == desk_id
                and (before is None or m.created_at < before)]
        return sorted(rows, key=lambda m: m.created_at)[-limit:]

    async def get_messages(self, message_ids: Sequence[Any]):
        self._check()
        ids = {_uuid(m) for m in message_ids}
        return [m for m in self.messages if m.id in ids]

    async def unanswered_owner_messages(self, desk_id=None):
        self._check()
        rows = [m for m in self.messages if m.author == "owner" and m.answered_at is None
                and (desk_id is None or m.desk_id == desk_id)]
        return sorted(rows, key=lambda m: m.created_at)

    async def mark_answered(self, message_ids, now) -> int:
        self._check()
        ids = {_uuid(m) for m in message_ids}
        n = 0
        for m in self.messages:
            if m.id in ids and m.author == "owner" and m.answered_at is None:
                m.answered_at = now
                n += 1
        return n

    async def bump_wake_attempts(self, message_ids) -> None:
        self._check()
        ids = {_uuid(m) for m in message_ids}
        for m in self.messages:
            if m.id in ids:
                m.wake_attempts += 1

    # ── deliveries ──────────────────────────────────────────────────────────
    async def add_delivery(self, desk_id, fields):
        self._check()
        key = fields.get("dedupe_key")
        if key:
            existing = next((d for d in self.deliveries
                             if d.desk_id == desk_id and d.dedupe_key == key), None)
            if existing is not None:
                return existing, False
        base = dict(id=uuid.uuid4(), desk_id=desk_id, item_id=None, what=None, why=None,
                    why_source=None, evidence=None, lanes=None, source=None, live=None,
                    cost_usd_list=None, feedback=None, feedback_note=None, feedback_at=None,
                    dedupe_key=None, delivered_at=_now(), created_at=_now())
        base.update({k: v for k, v in fields.items() if k in base and k not in ("id", "desk_id")})
        delivery = SimpleNamespace(**base)
        self.deliveries.append(delivery)
        return delivery, True

    async def get_delivery(self, delivery_id):
        self._check()
        return next((d for d in self.deliveries if d.id == _uuid(delivery_id)), None)

    async def list_deliveries(self, *, desk_id=None, since=None, limit=50):
        self._check()
        rows = [d for d in self.deliveries
                if (desk_id is None or d.desk_id == desk_id)
                and (since is None or d.delivered_at >= since)]
        return sorted(rows, key=lambda d: d.delivered_at, reverse=True)[:limit]

    # ── commits ─────────────────────────────────────────────────────────────
    async def add_commits(self, rows) -> int:
        self._check()
        seen = {(c.repo, c.sha) for c in self.commits}
        n = 0
        for row in rows:
            if (row["repo"], row["sha"]) in seen:
                continue
            seen.add((row["repo"], row["sha"]))
            self.commits.append(SimpleNamespace(id=uuid.uuid4(), created_at=_now(), **row))
            n += 1
        return n

    async def list_commits(self, desk_id, *, since=None, limit=50):
        self._check()
        rows = [c for c in self.commits if c.desk_id == desk_id
                and (since is None or c.committed_at >= since)]
        return sorted(rows, key=lambda c: c.committed_at, reverse=True)[:limit]

    async def commit_date(self, desk_id, sha):
        self._check()
        sha = (sha or "").strip().lower()
        if not rules.SHA_PREFIX.fullmatch(sha):
            return None
        times = [c.committed_at for c in self.commits
                 if c.desk_id == desk_id and c.sha.startswith(sha)]
        return max(times) if times else None

    async def last_commit_at(self, desk_id):
        self._check()
        times = [c.committed_at for c in self.commits if c.desk_id == desk_id]
        return max(times) if times else None

    # ── jobs ────────────────────────────────────────────────────────────────
    @staticmethod
    def _desk_of(job) -> str | None:
        if not rules.is_desk_job(job.payload, getattr(job, "created_by", None)):
            return None
        return job.payload["desk"].get("desk_id")

    async def recent_jobs(self, since, limit=500):
        self._check()
        rows = [j for j in self.jobs if j.created_at >= since]
        return sorted(rows, key=lambda j: j.created_at, reverse=True)[:limit]

    async def pm_jobs_in_flight(self, desk_id):
        self._check()
        return [j for j in self.jobs if j.kind in rules.DESK_KINDS
                and j.status in ("queued", "running") and self._desk_of(j) == desk_id]

    async def latest_pm_jobs(self, desk_id, since):
        self._check()
        rows = [j for j in self.jobs if j.kind in rules.DESK_KINDS
                and j.status in ("completed", "failed")
                and j.completed_at is not None and j.completed_at >= since
                and self._desk_of(j) == desk_id]
        return sorted(rows, key=lambda j: (j.completed_at or j.created_at, j.created_at))

    async def desk_overhead_usd(self, since) -> float:
        self._check()
        return float(sum((j.cost_usd_list or 0) for j in self.jobs
                         if j.kind in rules.DESK_KINDS and j.created_at >= since
                         and getattr(j, "created_by", None) == rules.DESK_CREATED_BY))

    # ── roll-ups ────────────────────────────────────────────────────────────
    async def counts_by_desk(self, since):
        self._check()
        out: dict[str, dict[str, Any]] = {}

        def row(desk_id):
            return out.setdefault(desk_id, {"working": 0, "blocked": 0, "shipped": 0,
                                            "last_shipped_at": None})

        for item in self.items:
            if rules.is_open(item.status):
                column = rules.board_column(item)
                if column:
                    row(item.desk_id)[column] += 1
        for d in self.deliveries:
            r = row(d.desk_id)
            if d.delivered_at >= since:
                r["shipped"] += 1
            if r["last_shipped_at"] is None or d.delivered_at > r["last_shipped_at"]:
                r["last_shipped_at"] = d.delivered_at
        return out
