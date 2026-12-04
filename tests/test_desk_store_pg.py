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
    # another lane's job is not the project office's, whatever it costs
    await _job(pg_ledger, kind="atlas-build", status="completed", cost_usd_list=9.0,
               created_by="scheduler", payload={"project_slug": "atlas"})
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


# ── work orders (phase 2) ───────────────────────────────────────────────────


async def _request(title="Add a chart"):
    return await store.create_item("atlas", "request", {"title": title, "body": "please"},
                                   created_by="owner")


def _order_fields(**over):
    base = dict(kind="pm-worker", lane="claude", title="Add the chart", brief="b" * 90,
                acceptance=["renders", "tests green"], evaluator="pm-evaluate")
    base.update(over)
    return base


async def test_orders_round_trip(pg_ledger):
    item = await _request()
    first = await store.create_order("atlas", item.id, _order_fields(title="one"))
    second = await store.create_order("atlas", item.id, _order_fields(
        title="two", depends_on=[str(first.id)], model="claude-opus-5", eval_focus="model quality"))
    assert first.status == "queued" and first.round == 1 and first.max_rounds == 2
    got = await store.get_order(second.id)
    assert got.depends_on == [str(first.id)] and got.model == "claude-opus-5"
    assert got.eval_focus == "model quality" and got.acceptance == ["renders", "tests green"]
    assert [o.title for o in await store.list_orders(item_id=item.id)] == ["one", "two"]
    await store.update_order(first.id, {"status": "passed"})
    assert [o.title for o in await store.list_orders(desk_id="atlas", open_only=True)] == ["two"]
    assert await store.list_orders(desk_id="pickem") == []
    assert await store.get_order("not-a-uuid") is None


async def test_update_order_is_guarded(pg_ledger):
    item = await _request()
    order = await store.create_order("atlas", item.id, _order_fields())
    moved = await store.update_order(order.id, {"status": "running"}, expect_status="queued")
    assert moved.status == "running" and moved.updated_at >= order.updated_at
    # a second tick that read it as `queued` must not advance it again
    assert await store.update_order(order.id, {"status": "evaluating"},
                                    expect_status="queued") is None
    assert (await store.get_order(order.id)).status == "running"
    assert await store.update_order(uuid.uuid4(), {"status": "failed"}) is None


async def test_order_for_job_finds_worker_and_evaluator(pg_ledger):
    item = await _request()
    worker, evaluator, other = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    order = await store.create_order("atlas", item.id, _order_fields())
    await store.update_order(order.id, {
        "job_id": worker, "eval_job_id": evaluator,
        "job_ids": [{"job": str(worker), "role": "worker", "round": 1},
                    {"job": str(evaluator), "role": "evaluator", "round": 1}]})
    assert (await store.order_for_job(worker)).id == order.id
    assert (await store.order_for_job(evaluator)).id == order.id
    assert await store.order_for_job(other) is None


async def test_worker_spend_counts_only_worker_jobs_of_this_request(pg_ledger):
    item, other_item = await _request(), await _request("Other")

    def payload(role):
        return {"desk": {"role": role, "desk_id": "atlas"}}

    w1 = await _job(pg_ledger, kind="pm-worker", payload=payload("worker"), cost_usd_list=4.0)
    w2 = await _job(pg_ledger, kind="pm-worker", payload=payload("worker"), cost_usd_list=6.5)
    ev = await _job(pg_ledger, kind="pm-evaluate", payload=payload("evaluator"), cost_usd_list=2.0)
    elsewhere = await _job(pg_ledger, kind="pm-worker", payload=payload("worker"),
                           cost_usd_list=9.0)
    order = await store.create_order("atlas", item.id, _order_fields())
    await store.update_order(order.id, {"job_ids": [
        {"job": str(w1.id), "role": "worker", "round": 1},
        {"job": str(ev.id), "role": "evaluator", "round": 1},
        {"job": str(w2.id), "role": "worker", "round": 2}]})
    other = await store.create_order("atlas", other_item.id, _order_fields())
    await store.update_order(other.id, {"job_ids": [
        {"job": str(elsewhere.id), "role": "worker", "round": 1}]})
    assert await store.worker_spend_usd(item.id) == pytest.approx(10.5)
    assert await store.worker_spend_usd(other_item.id) == pytest.approx(9.0)
    assert await store.worker_spend_usd(uuid.uuid4()) == 0.0
    since = datetime.now(timezone.utc) - timedelta(hours=1)
    assert await store.worker_jobs_since("atlas", since) == 3
    assert await store.worker_jobs_since("pickem", since) == 0
    assert await store.worker_jobs_since("atlas", datetime.now(timezone.utc) + timedelta(hours=1)) == 0
    assert set(await store.get_jobs([w1.id, ev.id, uuid.uuid4()])) == {w1.id, ev.id}


async def test_overhead_counts_pm_and_evaluator_roles_only(pg_ledger):
    def payload(role):
        return {"desk": {"role": role, "desk_id": "atlas"}}

    await _job(pg_ledger, status="completed", cost_usd_list=1.25)                       # pm
    await _job(pg_ledger, kind="pm-evaluate", payload=payload("evaluator"),
               status="completed", cost_usd_list=2.0)
    await _job(pg_ledger, kind="pm-worker", payload=payload("worker"),
               status="completed", cost_usd_list=7.0)                                    # not overhead
    await _job(pg_ledger, kind="pm-evaluate", payload=payload("evaluator"),
               created_by="dispatch-mcp", status="completed", cost_usd_list=50.0)        # forged
    since = datetime.now(timezone.utc) - timedelta(days=7)
    assert await store.desk_overhead_usd(since) == pytest.approx(3.25)
    assert await store.desk_work_usd(since) == pytest.approx(7.0)      # the worker, only
    assert await store.desk_work_usd(datetime.now(timezone.utc) + timedelta(hours=1)) == 0.0


async def test_recent_pm_outcomes_newest_first(pg_ledger):
    now = datetime.now(timezone.utc)
    for minutes, status in ((30, "completed"), (20, "failed"), (10, "failed"), (5, "running")):
        await _job(pg_ledger, status=status,
                   completed_at=None if status == "running" else now - timedelta(minutes=minutes))
    await _job(pg_ledger, status="failed", completed_at=now,
               payload={"desk": {"role": "pm", "desk_id": "pickem"}})
    assert await store.recent_pm_outcomes("atlas", 3) == ["failed", "failed", "completed"]
    assert await store.recent_pm_outcomes("atlas", 2) == ["failed", "failed"]
    assert await store.recent_pm_outcomes("knowledge") == []


async def test_commits_for_order_by_trailer(pg_ledger):
    order_id, job_id = uuid.uuid4(), uuid.uuid4()
    when = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)
    row = {"author": "a", "subject": "s", "job_id": None}
    await store.add_commits([
        {"desk_id": "atlas", "repo": "atlas", "sha": "a" * 40, "committed_at": when,
         "body": f"Add the chart\n\nDesk-Order: {order_id}", **row},
        {"desk_id": "atlas", "repo": "atlas", "sha": "b" * 40,
         "committed_at": when + timedelta(hours=1),
         "body": f"pm-worker-gpt: chart\n\nExecutor: codex\nJob: {job_id}", **row},
        {"desk_id": "atlas", "repo": "atlas", "sha": "c" * 40, "committed_at": when,
         "body": "unrelated", **row},
        {"desk_id": "pickem", "repo": "pickem", "sha": "d" * 40, "committed_at": when,
         "body": f"Desk-Order: {order_id}", **row},
    ])
    got = await store.commits_for_order("atlas", order_id, [str(job_id)])
    assert [c.sha[0] for c in got] == ["b", "a"]                       # newest first, this desk
    assert [c.sha[0] for c in await store.commits_for_order("atlas", order_id, [])] == ["a"]
    assert await store.commits_for_order("atlas", uuid.uuid4(), []) == []


async def test_delivery_feedback_is_stored_and_can_be_changed(pg_ledger):
    delivery, _ = await store.add_delivery("atlas", {
        "what": "Chart", "why": "asked", "why_source": "owner", "source": "request",
        "delivered_at": datetime.now(timezone.utc)})
    now = datetime.now(timezone.utc)
    up = await store.set_delivery_feedback(delivery.id, 1, None, now)
    assert up.feedback == 1 and up.feedback_note is None and up.feedback_at is not None
    down = await store.set_delivery_feedback(delivery.id, -1, "wrong week", now)
    assert down.feedback == -1 and down.feedback_note == "wrong week"
    assert await store.set_delivery_feedback(uuid.uuid4(), 1, None, now) is None


async def test_a_requests_approved_spend_is_stored(pg_ledger):
    item = await _request()
    assert item.spend_ok_usd is None
    updated = await store.update_item(item.id, {"spend_ok_usd": 37.5})
    assert float(updated.spend_ok_usd) == pytest.approx(37.5)


async def test_phase_2_review_fixes_in_sql(pg_ledger):
    def payload(role):
        return {"desk": {"role": role, "desk_id": "atlas"}}

    parent = await _job(pg_ledger, kind="deploy-director", payload=payload("worker"))
    lonely = await _job(pg_ledger, kind="deploy-director", payload=payload("worker"))
    await _job(pg_ledger, kind="project_redeploy", created_by="dispatch-mcp",
               payload={"project_slug": "atlas"}, parent_job_id=parent.id)
    # Children that are NOT a dispatched deploy: the runner's own clean-up job
    # (enqueued whenever the director's checkout was dirty), the director's
    # verify run, and a deploy somebody else's hand created.
    await _job(pg_ledger, kind="_writeback", created_by="writeback:ba8e3846",
               payload={}, parent_job_id=lonely.id)
    await _job(pg_ledger, kind="deploy-director", created_by="dispatch-mcp",
               payload={}, parent_job_id=lonely.id)
    await _job(pg_ledger, kind="server-deploy", created_by="escalation:1725e104",
               payload={}, parent_job_id=lonely.id)
    assert await store.dispatched_deploy(parent.id) is True
    assert await store.dispatched_deploy(lonely.id) is False
    # a worker row cancelled before it ever started is not a job the desk ran
    await _job(pg_ledger, kind="pm-worker", payload=payload("worker"), status="cancelled")
    await _job(pg_ledger, kind="pm-worker", payload=payload("worker"), status="cancelled",
               started_at=datetime.now(timezone.utc))
    since = datetime.now(timezone.utc) - timedelta(hours=1)
    assert await store.worker_jobs_since("atlas", since) == 3      # two directors + the started one


async def test_a_card_update_can_be_guarded_on_its_status(pg_ledger):
    # Approve is a compare-and-set: of two that both read "open", one wins.
    card = await store.create_item("atlas", "proposal", {
        "title": "Redeploy Atlas", "why": "w", "plan": ["one order"], "effort": "small"},
        created_by="pm:Ledger")
    first = await store.update_item(card.id, {"status": "approved"}, expect_status="open")
    second = await store.update_item(card.id, {"status": "approved"}, expect_status="open")
    assert first is not None and first.status == "approved" and second is None
    back = await store.update_item(card.id, {"status": "open"}, expect_status="approved")
    assert back is not None and back.status == "open" and back.closed_at is None


async def test_workers_in_flight_counts_queued_and_running_worker_jobs_of_every_desk(pg_ledger):
    def payload(role, desk="atlas"):
        return {"desk": {"role": role, "desk_id": desk}}
    await _job(pg_ledger, kind="pm-worker", payload=payload("worker"), status="running")
    await _job(pg_ledger, kind="pm-worker", payload=payload("worker", "pickem"), status="queued")
    await _job(pg_ledger, kind="pm-worker", payload=payload("worker"), status="completed")
    await _job(pg_ledger, kind="pm-evaluate", payload=payload("evaluator"), status="running")
    await _job(pg_ledger, kind="pm", payload=payload("pm"), status="running")
    await _job(pg_ledger, kind="pm-worker", created_by="dispatch-mcp", payload=payload("worker"),
               status="running")                      # forged: not a Desk job
    await _job(pg_ledger, kind="deploy-director", payload=payload("worker"), status="running")
    await _job(pg_ledger, kind="deploy_director", payload=payload("worker"), status="queued")
    assert await store.workers_in_flight() == 2       # a deploy director is not a builder


async def test_last_delivery_at_is_the_newest_delivery_of_one_request(pg_ledger):
    request = await store.create_item("atlas", "request", {"title": "A chart"}, created_by="owner")
    other = await store.create_item("atlas", "request", {"title": "Another"}, created_by="owner")
    assert await store.last_delivery_at(request.id) is None
    first, _ = await store.add_delivery("atlas", {"item_id": request.id, "what": "First",
                                                  "why": "asked", "why_source": "owner message", "source": "request",
        "delivered_at": datetime.now(timezone.utc)})
    second, _ = await store.add_delivery("atlas", {"item_id": request.id, "what": "Second",
                                                   "why": "asked", "why_source": "owner message", "source": "request",
        "delivered_at": datetime.now(timezone.utc)})
    await store.add_delivery("atlas", {"item_id": other.id, "what": "Other", "why": "asked",
                                       "why_source": "owner message", "source": "request",
        "delivered_at": datetime.now(timezone.utc)})
    assert await store.last_delivery_at(request.id) == max(first.created_at, second.created_at)
