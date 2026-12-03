"""The desk ledger store. One always-on test (a missing table becomes
`LedgerUnavailable`); the rest round-trip against a throwaway Postgres and
run only with AI_SERVER_RUN_DB_TESTS=1 (see tests/desk_pg.py)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.exc import IntegrityError, ProgrammingError

from src.desk import store
from src.models import Job

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)


# ── always on ───────────────────────────────────────────────────────────────

class _Missing:
    def __call__(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, *a, **k):
        from asyncpg.exceptions import UndefinedTableError
        raise ProgrammingError("SELECT 1", {}, UndefinedTableError(
            'relation "desk_items" does not exist'))

    async def get(self, *a, **k):
        return await self.execute()

    def add(self, *a, **k):
        pass

    async def commit(self):
        return await self.execute()


async def test_missing_table_becomes_ledger_unavailable(monkeypatch):
    monkeypatch.setattr(store, "async_session", _Missing())
    with pytest.raises(store.LedgerUnavailable, match="migration 009"):
        await store.list_items(desk_id="atlas")
    with pytest.raises(store.LedgerUnavailable):
        await store.current_manager("atlas")
    with pytest.raises(store.LedgerUnavailable):
        await store.log_event("atlas", "tick", "x")


async def test_other_database_errors_pass_through(monkeypatch):
    class _Broken(_Missing):
        async def execute(self, *a, **k):
            raise ProgrammingError("SELECT 1", {}, RuntimeError("syntax error"))

    monkeypatch.setattr(store, "async_session", _Broken())
    with pytest.raises(ProgrammingError):
        await store.list_items(desk_id="atlas")


# ── round-trips (opt-in) ────────────────────────────────────────────────────

async def _job(factory, **over) -> Job:
    base = dict(kind="pm", description="d", status="queued", created_by="desk",
                payload={"desk": {"role": "pm", "desk_id": "atlas", "mode": "respond"}})
    base.update(over)
    job = Job(**base)
    async with factory() as s:
        s.add(job)
        await s.commit()
        await s.refresh(job)
    return job


async def test_one_current_manager_per_desk(pg_ledger):
    first = await store.hire_manager("atlas", "Ledger", "dry")
    assert (await store.current_manager("atlas")).id == first.id
    with pytest.raises(IntegrityError):
        await store.hire_manager("atlas", "Tally", "auditor", generation=2)
    await store.update_manager(first.id, status="fired", fired_at=NOW, fire_reason="slow")
    second = await store.hire_manager("atlas", "Tally", "auditor", generation=2)
    assert (await store.current_manager("atlas")).id == second.id
    assert [m.name for m in await store.list_managers()] == ["Tally"]
    assert {m.name for m in await store.list_managers(include_fired=True)} == {"Ledger", "Tally"}
    assert await store.current_manager("pickem") is None


async def test_create_item_defaults(pg_ledger):
    item = await store.create_item("atlas", "workstream", {"title": "Trader loop"},
                                   created_by="pm:Ledger")
    assert item.status == "working" and item.severity == "normal"
    assert item.created_by == "pm:Ledger" and item.closed_at is None
    request = await store.create_item("atlas", "request", {"title": "Add a chart"},
                                      created_by="owner")
    assert request.status == "open"
    # a column the caller may not set is ignored, not written
    odd = await store.create_item("atlas", "request", {"title": "x", "id": uuid.uuid4(),
                                                       "desk_id": "pickem"}, created_by="pm")
    assert odd.desk_id == "atlas"


async def test_upsert_by_source_updates_open_row_and_creates_after_close(pg_ledger):
    fields = {"title": "Rotate keys", "why": "leaked", "steps": ["a"], "source_ref": "ctx:40"}
    a, created = await store.upsert_item_by_source("atlas", "owner_action", fields,
                                                   created_by="pm:Ledger")
    assert created
    b, created = await store.upsert_item_by_source(
        "atlas", "owner_action", {**fields, "title": "Rotate the keys"}, created_by="pm:Ledger")
    assert not created and b.id == a.id and b.title == "Rotate the keys"
    # the same source on another desk is a different card
    c, created = await store.upsert_item_by_source("pickem", "owner_action", fields,
                                                   created_by="pm:Gus")
    assert created and c.id != a.id
    await store.update_item(a.id, {"status": "done"})
    d, created = await store.upsert_item_by_source("atlas", "owner_action", fields,
                                                   created_by="pm:Ledger")
    assert created and d.id != a.id


async def test_update_item_stamps_closed_at_and_reopen_clears_it(pg_ledger):
    item = await store.create_item("atlas", "request", {"title": "x"}, created_by="owner")
    done = await store.update_item(item.id, {"status": "cancelled"})
    assert done.closed_at is not None and done.updated_at >= item.updated_at
    reopened = await store.update_item(item.id, {"status": "open"})
    assert reopened.closed_at is None
    before = reopened.as_of
    verified = await store.update_item(item.id, {"title": "y"}, touch_as_of=True)
    assert verified.as_of > before and verified.title == "y"
    assert await store.update_item(uuid.uuid4(), {"title": "z"}) is None


async def test_list_items_filters(pg_ledger):
    await store.create_item("atlas", "request", {"title": "open one"}, created_by="owner")
    closed = await store.create_item("atlas", "request", {"title": "closed one"},
                                     created_by="owner")
    await store.update_item(closed.id, {"status": "closed"})
    await store.create_item("atlas", "owner_action",
                            {"title": "act", "why": "w", "steps": ["s"], "source_ref": "r"},
                            created_by="pm")
    await store.create_item("pickem", "request", {"title": "other desk"}, created_by="owner")
    assert {i.title for i in await store.list_items(desk_id="atlas")} == {"open one", "act"}
    assert {i.title for i in await store.list_items(desk_id="atlas", open_only=False)} == {
        "open one", "closed one", "act"}
    assert {i.title for i in await store.list_items(kinds=["owner_action"])} == {"act"}
    assert len(await store.list_items()) == 3


async def test_set_check_notes(pg_ledger):
    item = await store.create_item("atlas", "request", {"title": "x"}, created_by="owner")
    await store.set_check_notes([(item.id, "Not delivered: recorded 1 min ago, not planned yet")],
                                NOW)
    got = await store.get_item(item.id)
    assert got.check_note.startswith("Not delivered") and got.checked_at == NOW


async def test_unanswered_then_answered(pg_ledger):
    m1 = await store.add_message("atlas", "owner", "why did the build fail?")
    await store.add_message("atlas", "pm", "looking")
    m3 = await store.add_message("pickem", "owner", "standings?")
    assert [m.id for m in await store.unanswered_owner_messages("atlas")] == [m1.id]
    assert {m.id for m in await store.unanswered_owner_messages()} == {m1.id, m3.id}
    await store.bump_wake_attempts([m1.id])
    assert (await store.unanswered_owner_messages("atlas"))[0].wake_attempts == 1
    assert await store.mark_answered([m1.id], NOW) == 1
    assert await store.mark_answered([m1.id], NOW) == 0          # already answered
    assert await store.unanswered_owner_messages("atlas") == []
    assert [m.body for m in await store.list_messages("atlas")] == [
        "why did the build fail?", "looking"]                     # oldest first
    assert [m.desk_id for m in await store.get_messages([m1.id, m3.id])] in (
        ["atlas", "pickem"], ["pickem", "atlas"])


async def test_add_commits_is_idempotent(pg_ledger):
    rows = [dict(desk_id="atlas", repo="atlas", sha="a" * 40, author="A", subject="one",
                 body=None, committed_at=NOW - timedelta(hours=2), job_id=None, order_id=None),
            dict(desk_id="atlas", repo="atlas", sha="b" * 40, author="A", subject="two",
                 body="Job: x", committed_at=NOW - timedelta(hours=1), job_id=uuid.uuid4(),
                 order_id=None)]
    assert await store.add_commits(rows) == 2
    assert await store.add_commits(rows) == 0
    assert await store.add_commits([]) == 0
    assert [c.subject for c in await store.list_commits("atlas")] == ["two", "one"]
    assert await store.last_commit_at("atlas") == NOW - timedelta(hours=1)
    assert await store.last_commit_at("pickem") is None
    since = NOW - timedelta(minutes=90)
    assert [c.subject for c in await store.list_commits("atlas", since=since)] == ["two"]


async def test_delivery_dedupe(pg_ledger):
    fields = dict(what="Chart", why="asked", why_source="owner message", source="session",
                  delivered_at=NOW, dedupe_key="a" * 40)
    first, created = await store.add_delivery("atlas", fields)
    assert created
    again, created = await store.add_delivery("atlas", {**fields, "what": "Chart v2"})
    assert not created and again.id == first.id and again.what == "Chart"
    other, created = await store.add_delivery("atlas", {**fields, "dedupe_key": None})
    assert created and other.id != first.id
    assert len(await store.list_deliveries(desk_id="atlas")) == 2
    assert await store.list_deliveries(desk_id="atlas", since=NOW + timedelta(seconds=1)) == []


async def test_counts_by_desk(pg_ledger):
    await store.create_item("atlas", "request", {"title": "a"}, created_by="owner")
    await store.create_item("atlas", "workstream", {"title": "b"}, created_by="pm")
    await store.create_item("atlas", "request",
                            {"title": "c", "status": "blocked", "blocked_on": "quota"},
                            created_by="owner")
    await store.create_item("atlas", "owner_action",
                            {"title": "d", "why": "w", "steps": ["s"], "source_ref": "r"},
                            created_by="pm")
    await store.add_delivery("atlas", dict(what="x", why="y", why_source="z", source="loop",
                                           delivered_at=NOW - timedelta(days=1)))
    await store.add_delivery("atlas", dict(what="old", why="y", why_source="z", source="loop",
                                           delivered_at=NOW - timedelta(days=30)))
    counts = await store.counts_by_desk(NOW - timedelta(days=7))
    assert counts["atlas"]["working"] == 2 and counts["atlas"]["blocked"] == 1
    assert counts["atlas"]["shipped"] == 1
    assert counts["atlas"]["last_shipped_at"] == NOW - timedelta(days=1)
    assert "pickem" not in counts


async def test_pm_jobs_in_flight_filters_by_desk(pg_ledger):
    queued = await _job(pg_ledger)
    running = await _job(pg_ledger, status="running")
    await _job(pg_ledger, status="completed")
    await _job(pg_ledger, payload={"desk": {"role": "pm", "desk_id": "pickem",
                                            "mode": "respond"}})
    await _job(pg_ledger, kind="atlas-build", payload={"project_slug": "atlas"})
    got = {j.id for j in await store.pm_jobs_in_flight("atlas")}
    assert got == {queued.id, running.id}


async def test_latest_pm_jobs_and_recent_jobs(pg_ledger):
    now = datetime.now(timezone.utc)
    done = await _job(pg_ledger, status="completed", completed_at=now - timedelta(minutes=2))
    failed = await _job(pg_ledger, status="failed", completed_at=now - timedelta(minutes=1))
    await _job(pg_ledger)                                         # still queued
    since = now - timedelta(hours=1)
    assert [j.id for j in await store.latest_pm_jobs("atlas", since)] == [done.id, failed.id]
    assert len(await store.recent_jobs(since)) == 3
    assert await store.recent_jobs(now + timedelta(hours=1)) == []


async def test_latest_pm_jobs_goes_by_when_the_job_finished(pg_ledger):
    # An intake that waited five days in the queue (a long quota pause) and
    # finished an hour ago must still be seen.
    now = datetime.now(timezone.utc)
    waited = await _job(pg_ledger, status="completed", created_at=now - timedelta(days=5),
                        completed_at=now - timedelta(hours=1))
    await _job(pg_ledger, status="completed", created_at=now - timedelta(days=9),
               completed_at=now - timedelta(days=8))              # finished long ago
    got = await store.latest_pm_jobs("atlas", now - timedelta(days=3))
    assert [j.id for j in got] == [waited.id]


async def test_only_jobs_the_desk_created_count_as_pm_jobs(pg_ledger):
    # Same kind, same payload, but enqueued through the dispatch tool: not ours.
    now = datetime.now(timezone.utc)
    real = await _job(pg_ledger)
    await _job(pg_ledger, created_by="dispatch-mcp")
    assert {j.id for j in await store.pm_jobs_in_flight("atlas")} == {real.id}
    done = await _job(pg_ledger, status="completed", completed_at=now, cost_usd_list=1.0)
    await _job(pg_ledger, status="completed", completed_at=now, cost_usd_list=5.0,
               created_by="dispatch-mcp")
    since = now - timedelta(hours=1)
    assert [j.id for j in await store.latest_pm_jobs("atlas", since)] == [done.id]
    assert await store.desk_overhead_usd(since) == pytest.approx(1.0)


async def test_open_item_by_source(pg_ledger):
    fields = {"title": "Rotate keys", "why": "w", "steps": ["a"], "source_ref": "ctx:40"}
    card = await store.create_item("atlas", "owner_action", fields, created_by="pm")
    assert (await store.open_item_by_source("atlas", "ctx:40")).id == card.id
    assert await store.open_item_by_source("pickem", "ctx:40") is None
    assert await store.open_item_by_source("atlas", "ctx:41") is None
    await store.update_item(card.id, {"status": "done"})
    assert await store.open_item_by_source("atlas", "ctx:40") is None


async def test_list_events(pg_ledger):
    await store.log_event("atlas", "tick", "collector_problem",
                          data={"repo": "atlas", "problem": "git fetch failed: x"})
    await store.log_event("atlas", "tick", "collector_problem",
                          data={"repo": "atlas", "problem": "git timed out after 20 s"})
    await store.log_event("pickem", "tick", "collector_problem", data={"repo": "pickem"})
    await store.log_event("atlas", "tick", "pm_wake_system")
    since = datetime.now(timezone.utc) - timedelta(hours=1)
    got = await store.list_events("atlas", "collector_problem", since)
    assert [e.data["problem"] for e in got] == [
        "git timed out after 20 s", "git fetch failed: x"]            # newest first
    assert len(await store.list_events("atlas", "collector_problem", since, limit=1)) == 1
    later = datetime.now(timezone.utc) + timedelta(hours=1)
    assert await store.list_events("atlas", "collector_problem", later) == []


async def test_desk_overhead_sums_only_desk_kinds(pg_ledger):
    await _job(pg_ledger, status="completed", cost_usd_list=1.25)
    await _job(pg_ledger, status="completed", cost_usd_list=0.75)
    await _job(pg_ledger, kind="atlas-build", status="completed", cost_usd_list=9.0)
    since = datetime.now(timezone.utc) - timedelta(days=7)
    assert await store.desk_overhead_usd(since) == pytest.approx(2.0)
    assert await store.desk_overhead_usd(datetime.now(timezone.utc) + timedelta(hours=1)) == 0.0


async def test_events_and_wake_counts(pg_ledger):
    job_id = uuid.uuid4()
    await store.log_event("atlas", "tick", "pm_wake_system", data={"mode": "standup"})
    await store.log_event("atlas", "owner", "pm_wake_owner", data={"mode": "respond"})
    await store.log_event("atlas", "tick", "pm_job_seen", job_id=job_id)
    await store.log_event("pickem", "tick", "pm_wake_system")
    day_start = datetime.now(timezone.utc) - timedelta(hours=1)
    assert await store.count_events("atlas", "pm_wake_system", day_start) == 1
    assert await store.event_job_ids("atlas", "pm_job_seen", day_start) == {job_id}
    assert await store.event_job_ids("pickem", "pm_job_seen", day_start) == set()


async def test_alerted_item_ids(pg_ledger):
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await store.log_event("atlas", "tick", "needs_you_alert", item_id=a)
    await store.log_event("pickem", "tick", "needs_you_alert", item_id=b)
    await store.log_event("atlas", "tick", "item_updated", item_id=c)   # another event kind
    assert await store.alerted_item_ids([a, b, c]) == {a, b}
    assert await store.alerted_item_ids([c]) == set()
    assert await store.alerted_item_ids([]) == set()


async def test_commit_date(pg_ledger):
    when = datetime(2026, 11, 20, 15, 0, tzinfo=timezone.utc)
    later = when + timedelta(days=2)
    row = {"author": "a", "subject": "s", "body": None, "job_id": None}
    await store.add_commits([
        {"desk_id": "atlas", "repo": "atlas", "sha": "abc1234" + "0" * 33, "committed_at": when, **row},
        {"desk_id": "atlas", "repo": "atlas-web", "sha": "abc1234" + "9" * 33, "committed_at": later, **row},
        {"desk_id": "pickem", "repo": "pickem", "sha": "fff0000" + "0" * 33, "committed_at": when, **row},
    ])
    assert await store.commit_date("atlas", "abc1234" + "0" * 33) == when
    assert await store.commit_date("atlas", "ABC1234") == later       # a prefix: the newest match
    assert await store.commit_date("atlas", "fff0000") is None        # another desk's commit
    assert await store.commit_date("atlas", "abc12") is None          # too short to mean one commit
    assert await store.commit_date("atlas", "abc1234%") is None       # not a sha
