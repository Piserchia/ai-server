"""The desk tick: the free once-a-minute check, and the runner hooks that
keep desk jobs out of the escalation chain and the Telegram failure card."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.config import settings
from src.db import QUEUE_JOBS
from src.desk import actions, orders, tick
from src.desk.config import load_desks
from src.desk.store import LedgerUnavailable
from src.desk.tick import TickState
from tests.desk_fakes import FakeStore

REPO = Path(__file__).resolve().parent.parent
DESKS = load_desks(REPO / "desk.yml")
PM_PAYLOAD = {"desk": {"role": "pm", "desk_id": "atlas", "mode": "respond"}}


def _now() -> datetime:
    return datetime.now(timezone.utc)


@pytest.fixture
async def world(monkeypatch, fake_redis):
    fake = FakeStore()
    fake.collect_calls = 0
    fake.paused = False

    fake.collect_gate = None          # set to an asyncio.Event to make collection hang

    async def collect_once(desks):
        fake.collect_calls += 1
        if fake.collect_gate is not None:
            await fake.collect_gate.wait()
        return {d: 0 for d in desks}

    async def is_paused():
        return fake.paused, None, ""

    for module in (tick, actions):
        monkeypatch.setattr(module, "store", fake)
        monkeypatch.setattr(module, "load_desks", lambda: DESKS)
        monkeypatch.setattr(module, "redis", fake_redis)
    monkeypatch.setattr(actions, "async_session", fake.session_factory())
    monkeypatch.setattr(tick.collector, "collect_once", collect_once)
    monkeypatch.setattr(tick.quota, "is_paused", is_paused)
    monkeypatch.setattr(settings, "desk_enabled", True)
    monkeypatch.setattr(settings, "desk_weekly_budget_usd", 40.0)
    monkeypatch.setattr(settings, "desk_system_wakes_per_day", 6)
    fake.redis = fake_redis

    # Urgent-card alerts go to a recorder, never to the real outbox.
    fake.notices = []
    fake.notice_fails = False

    async def enqueue_notice(notice):
        if fake.notice_fails:
            return None
        fake.notices.append(notice)
        return uuid.uuid4()

    monkeypatch.setattr(tick, "enqueue_notice", enqueue_notice)
    monkeypatch.setattr(settings, "desk_alerts_enabled", True)
    monkeypatch.setattr(settings, "desk_public_url", "")

    # Work orders (phase 2): the caps are pinned, a worker's audit log is a
    # dict the test fills, and cancelling a job is recorded, not done.
    monkeypatch.setattr(settings, "desk_orders_enabled", True)
    monkeypatch.setattr(settings, "desk_orders_per_request", 6)
    monkeypatch.setattr(settings, "desk_worker_jobs_per_day", 8)
    monkeypatch.setattr(settings, "desk_request_pause_usd", 25.0)
    monkeypatch.setattr(settings, "desk_worker_session_s", 4500)
    monkeypatch.setattr(settings, "desk_workers_at_once", 4)
    monkeypatch.setattr(settings, "desk_owner_wakes_per_day", 30)
    fake.audit = {}
    fake.cancelled_jobs = []
    monkeypatch.setattr(tick.audit_log, "read",
                        lambda job_id, limit=None: fake.audit.get(str(job_id), []))

    async def cancel_job_durable(job, *, stage):
        fake.cancelled_jobs.append((job.id, stage))
        job.status = "cancelled"
        return "cancelled_queued"

    monkeypatch.setattr(actions, "cancel_job_durable", cancel_job_durable)
    return fake


def _pm_jobs(fake, desk_id="atlas"):
    return [j for j in fake.jobs if j.kind == "pm"
            and (j.payload or {}).get("desk", {}).get("desk_id") == desk_id]


# ── basics ──────────────────────────────────────────────────────────────────

async def test_disabled_tick_does_nothing(world, monkeypatch):
    monkeypatch.setattr(settings, "desk_enabled", False)
    out = await tick.tick_once(_now(), TickState())
    assert out == {"disabled": True}
    assert world.managers == [] and world.collect_calls == 0


async def test_first_tick_hires_and_seeds_once(world):
    state = TickState()
    out = await tick.tick_once(_now(), state)
    assert sorted(out["hired"]) == sorted(DESKS) and out["seeded"] == 3
    assert state.started is True
    out = await tick.tick_once(_now(), state)
    assert out["hired"] == [] and out["seeded"] == 0
    assert len(world.managers) == 8
    assert len([i for i in world.items if i.source == "seed"]) == 3


async def _settle(state) -> None:
    """Let a background collection finish (it runs beside the tick)."""
    if state.collect_task is not None:
        await asyncio.wait([state.collect_task], timeout=2)


async def test_collect_interval(world):
    state = TickState()
    start = _now()
    await tick.tick_once(start, state)
    await _settle(state)
    await tick.tick_once(start + timedelta(seconds=60), state)
    await tick.tick_once(start + timedelta(seconds=599), state)
    await _settle(state)
    assert world.collect_calls == 1
    await tick.tick_once(start + timedelta(seconds=600), state)
    await _settle(state)
    assert world.collect_calls == 2


async def test_a_hung_collection_never_holds_up_the_tick(world):
    # Review finding I4: with the network down every `git fetch` waits out its
    # timeout. Notes and re-wakes must not wait with it.
    world.collect_gate = asyncio.Event()
    state = TickState()
    now = _now()
    out = await asyncio.wait_for(tick.tick_once(now, state), timeout=2)
    await asyncio.sleep(0)                          # let the background task start
    assert out["collected"] is None and world.collect_calls == 1
    item = await world.create_item("atlas", "request", {"title": "x"}, created_by="owner")
    message = await world.add_message("atlas", "owner", "hello?")
    message.created_at = now - timedelta(minutes=10)
    out = await asyncio.wait_for(
        tick.tick_once(now + timedelta(seconds=700), state), timeout=2)
    assert out["notes"] == 1 and item.check_note and out["rewoken"] == ["atlas"]
    assert world.collect_calls == 1                 # no second collection piled on the first
    world.collect_gate.set()
    await _settle(state)
    out = await tick.tick_once(now + timedelta(seconds=760), state)
    assert out["collected"] == {d: 0 for d in DESKS}        # reported once it finished
    await _settle(state)


async def test_a_failed_collection_is_logged_and_tried_again(world, monkeypatch, caplog):
    async def boom(desks):
        world.collect_calls += 1
        raise RuntimeError("git exploded")

    monkeypatch.setattr(tick.collector, "collect_once", boom)
    state = TickState()
    now = _now()
    await tick.tick_once(now, state)
    await _settle(state)
    with caplog.at_level("ERROR", logger="src.desk.tick"):
        out = await tick.tick_once(now + timedelta(seconds=60), state)
    assert out["collected"] is None and "desk collector failed" in caplog.text
    await tick.tick_once(now + timedelta(seconds=tick.COLLECT_EVERY_S), state)
    await _settle(state)
    assert world.collect_calls == 2


async def test_one_failing_step_does_not_starve_the_others(world, monkeypatch, caplog):
    # Review finding m15/m9: steps are independent.
    state = TickState()
    now = _now()
    await tick.tick_once(now, state)
    message = await world.add_message("atlas", "owner", "hello?")
    message.created_at = now - timedelta(minutes=10)

    async def broken(*a, **k):
        raise RuntimeError("notes query broke")

    monkeypatch.setattr(tick, "_write_check_notes", broken)
    with caplog.at_level("ERROR", logger="src.desk.tick"):
        out = await tick.tick_once(now + timedelta(seconds=60), state)
    assert out["rewoken"] == ["atlas"]
    assert out["errors"] == ["check notes: RuntimeError"]
    assert "desk tick step failed: check notes" in caplog.text


async def test_seeding_failure_is_retried_and_does_not_stop_the_tick(world, monkeypatch):
    calls = {"n": 0}
    real = actions.ensure_seed_cards

    async def flaky(desks):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("unique index")
        return await real(desks)

    monkeypatch.setattr(tick.actions, "ensure_seed_cards", flaky)
    state = TickState()
    now = _now()
    out = await tick.tick_once(now, state)
    assert out["errors"] == ["first run: RuntimeError"] and state.started is False
    assert len(world.managers) == 8                     # hiring happened, the rest ran
    out = await tick.tick_once(now + timedelta(seconds=60), state)
    assert out["seeded"] == 3 and state.started is True and "errors" not in out


async def test_check_notes_written_only_on_change(world):
    state = TickState()
    now = _now()
    await tick.tick_once(now, state)
    item = await world.create_item("atlas", "request", {"title": "Add a chart"},
                                   created_by="owner")
    item.created_at = now - timedelta(hours=2)
    out = await tick.tick_once(now, state)
    assert out["notes"] == 1
    assert item.check_note == "Not delivered: asked 2 h ago, not planned yet"
    assert item.checked_at == now
    # same words a minute later → not rewritten
    out = await tick.tick_once(now + timedelta(seconds=60), state)
    assert out["notes"] == 0 and item.checked_at == now
    # still the same words, but the stamp is ten minutes old → refreshed
    out = await tick.tick_once(now + timedelta(seconds=tick.NOTE_REFRESH_S), state)
    assert out["notes"] == 1
    # the words changed → rewritten at once
    item.status = "delivered"
    out = await tick.tick_once(now + timedelta(seconds=tick.NOTE_REFRESH_S + 60), state)
    assert out["notes"] == 1 and item.check_note == "Delivered"


async def test_check_note_says_when_no_manager_is_active(world):
    state = TickState()
    now = _now()
    await tick.tick_once(now, state)
    (await world.current_manager("atlas")).status = "paused"
    item = await world.create_item("atlas", "request", {"title": "x"}, created_by="owner")
    await tick.tick_once(now, state)
    assert item.check_note == "Not delivered: no manager is active on this desk"


# ── urgent "Needs you" alerts ───────────────────────────────────────────────


async def _urgent(world, desk_id="atlas", **over):
    fields = {"title": "Renew the data key", "why": "Prices stop updating on Friday",
              "unblocks": "the nightly refresh", "steps": ["Log in", "Renew"],
              "effort": "5 minutes", "source_ref": f"docs/OWNER.md#{uuid.uuid4().hex[:6]}",
              "severity": "high"}
    fields.update(over)
    return await world.create_item(desk_id, "owner_action", fields, created_by="pm:Ledger")


async def _started(world):
    """A tick state past the first run, with the launch cards' alert out of the way."""
    state = TickState()
    now = _now()
    await tick.tick_once(now, state)
    world.notices.clear()
    state.last_alert = None
    return state, now


def _alert_marks(world, desk_id="atlas"):
    return [e.item_id for e in world.events
            if e.event == "needs_you_alert" and e.desk_id == desk_id]


async def test_a_seeded_urgent_card_is_alerted_on_the_first_tick(world):
    out = await tick.tick_once(_now(), TickState())
    assert out["alerts"] == 1 and len(world.notices) == 1
    notice = world.notices[0]
    assert notice.notice_kind == "desk_needs_you" and notice.severity == "warn"
    assert "Cloudflare Access" in notice.body and DESKS["platform"].label in notice.body


async def test_an_urgent_card_is_alerted_exactly_once(world):
    state, now = await _started(world)
    item = await _urgent(world)
    out = await tick.tick_once(now + timedelta(seconds=60), state)
    assert out["alerts"] == 1 and len(world.notices) == 1
    body = world.notices[0].body
    assert "Renew the data key" in body and DESKS["atlas"].label in body
    assert _alert_marks(world) == [item.id]
    out = await tick.tick_once(now + timedelta(seconds=120 + tick.ALERT_GAP_S), state)
    assert out["alerts"] == 0 and len(world.notices) == 1


async def test_ordinary_snoozed_and_closed_cards_are_not_alerted(world):
    state, now = await _started(world)
    await _urgent(world, severity="normal")
    await _urgent(world, snoozed_until=now + timedelta(days=1))
    await _urgent(world, status="done")
    await world.create_item("atlas", "request", {"title": "x", "severity": "high"},
                            created_by="owner")
    out = await tick.tick_once(now + timedelta(seconds=60), state)
    assert out["alerts"] == 0 and world.notices == []


async def test_several_urgent_cards_make_one_message(world):
    state, now = await _started(world)
    for title in ("One", "Two", "Three"):
        await _urgent(world, title=title)
    out = await tick.tick_once(now + timedelta(seconds=60), state)
    assert out["alerts"] == 3 and len(world.notices) == 1
    body = world.notices[0].body
    assert body.startswith("3 urgent items need you")
    assert all(title in body for title in ("One", "Two", "Three"))
    assert len(_alert_marks(world)) == 3


async def test_alert_messages_keep_a_gap(world):
    state, now = await _started(world)
    await _urgent(world, title="First")
    await tick.tick_once(now + timedelta(seconds=60), state)
    await _urgent(world, title="Second")
    out = await tick.tick_once(now + timedelta(seconds=120), state)
    assert out["alerts"] == 0 and len(world.notices) == 1
    out = await tick.tick_once(now + timedelta(seconds=60 + tick.ALERT_GAP_S), state)
    assert out["alerts"] == 1 and "Second" in world.notices[1].body


async def test_an_alert_that_could_not_be_queued_is_tried_again(world):
    state, now = await _started(world)
    await _urgent(world)
    world.notice_fails = True
    out = await tick.tick_once(now + timedelta(seconds=60), state)
    assert out["alerts"] == 0 and _alert_marks(world) == []
    world.notice_fails = False
    out = await tick.tick_once(now + timedelta(seconds=120), state)
    assert out["alerts"] == 1 and len(_alert_marks(world)) == 1


async def test_an_urgent_card_on_a_desk_that_no_longer_exists_is_skipped(world):
    state, now = await _started(world)
    await _urgent(world, desk_id="retired-desk", title="Orphan")
    await _urgent(world, title="Still here")
    out = await tick.tick_once(now + timedelta(seconds=60), state)
    assert out["alerts"] == 1 and "errors" not in out
    assert "Still here" in world.notices[0].body and "Orphan" not in world.notices[0].body


async def test_an_alert_mark_names_the_notice_it_went_out_in(world):
    state, now = await _started(world)
    await _urgent(world)
    await tick.tick_once(now + timedelta(seconds=60), state)
    mark = next(e for e in world.events
                if e.event == "needs_you_alert" and e.desk_id == "atlas")
    assert uuid.UUID(mark.data["notice_id"])


async def test_alerts_can_be_switched_off(world, monkeypatch):
    monkeypatch.setattr(settings, "desk_alerts_enabled", False)
    out = await tick.tick_once(_now(), TickState())
    assert out["alerts"] == 0 and world.notices == []


async def test_an_alert_links_to_the_card_when_the_address_is_set(world, monkeypatch):
    monkeypatch.setattr(settings, "desk_public_url", "https://desk.example/")
    state, now = await _started(world)
    item = await _urgent(world)
    await tick.tick_once(now + timedelta(seconds=60), state)
    assert f"https://desk.example/desk#/p/atlas/i/{item.id}" in world.notices[0].body


async def test_a_failing_alert_step_does_not_stop_the_tick(world, monkeypatch, caplog):
    state, now = await _started(world)
    await _urgent(world)

    async def boom(notice):
        raise RuntimeError("outbox down")

    monkeypatch.setattr(tick, "enqueue_notice", boom)
    out = await tick.tick_once(now + timedelta(seconds=60), state)
    assert out["alerts"] == 0 and any(e.startswith("alerts") for e in out["errors"])


# ── work orders: the orchestrator (phase 2) ─────────────────────────────────

ORDER_BRIEF = ("Goal: add a weekly chart to the standings page. Context: the page is "
               "app/web/standings.py. Constraints: no new dependency.")
# The tick compares a test call against the SERVER's wrapper, path and all.
WRAPPER = str(Path(settings.server_root) / orders.TEST_WRAPPER)

TEST_RUN = [
    {"kind": "workspace_created", "base_sha": "abc1234"},
    {"kind": "tool_use", "tool_name": "Bash", "tool_use_id": "t1",
     "input": {"command": f'bash "{WRAPPER}" pytest -q'}},
    {"kind": "tool_result", "tool_use_id": "t1", "is_error": False,
     "result_preview": "DESK-TEST exit=0 cmd=pytest -q\n412 passed"},
]


async def _ordered(world, desk_id="atlas", title="Add the chart", **over):
    request = await world.create_item(desk_id, "request", {
        "title": "A chart of weekly scores", "body": "Can I see each week as a chart?",
        "status": "working"}, created_by="owner")
    fields = dict(kind="pm-worker", lane="claude", title=title, brief=ORDER_BRIEF,
                  acceptance=["The chart renders for week 9", "pytest is green"],
                  evaluator="pm-evaluate")
    fields.update(over)
    return request, await world.create_order(desk_id, request.id, fields)


def _job_of(world, order, role="worker"):
    key = order.job_id if role == "worker" else order.eval_job_id
    return next(j for j in world.jobs if j.id == key)


def _end(job, status="completed", reason="ok", *, cost=None, error=None):
    """The job ended — ten minutes ago, so the short wait for the second code
    review of a worker's push (tick.REVIEW_WAIT_S) is over unless a test says
    otherwise."""
    job.status, job.terminal_reason = status, reason
    job.cost_usd_list, job.error_message = cost, error
    job.completed_at = _now() - timedelta(minutes=10)


class _Clock:
    """Ticks a minute apart, on a state that is past the first run."""

    def __init__(self, state, now):
        self.state, self.now = state, now

    async def tick(self):
        self.now += timedelta(seconds=60)
        return await tick.tick_once(self.now, self.state)


async def _clock(world) -> _Clock:
    state, now = await _started(world)
    return _Clock(state, now)


async def _to_evaluating(world, clock, order, *, cost=6.0):
    await clock.tick()                                   # queued → running
    worker = _job_of(world, order)
    world.audit[str(worker.id)] = TEST_RUN
    _end(worker, cost=cost)
    await clock.tick()                                   # running → evaluating
    return worker, _job_of(world, order, "evaluator")


def _verdict(order, verdict, findings=()):
    order.verdict, order.findings = verdict, list(findings)
    order.evidence = {**(order.evidence or {}), "verdict_round": order.round}


async def test_a_queued_order_starts_a_worker(world):
    clock = await _clock(world)
    request, order = await _ordered(world)
    out = await clock.tick()
    assert out["orders"]["started"] == 1 and order.status == "running" and order.round == 1
    job = _job_of(world, order)
    assert job.kind == "pm-worker" and job.created_by == "desk" and job.status == "queued"
    assert job.payload["desk"] == {"role": "worker", "desk_id": "atlas",
                                   "item_id": str(request.id), "order_id": str(order.id),
                                   "round": 1}
    assert str(job.id) in await world.redis.lrange(QUEUE_JOBS, 0, -1)
    # a minute later, with the worker still alive, nothing more is started
    out = await clock.tick()
    assert out["orders"]["started"] == 0 and len(order.job_ids) == 1


async def test_a_finished_worker_starts_the_evaluator_with_the_recorded_evidence(world):
    clock = await _clock(world)
    _, order = await _ordered(world)
    await clock.tick()
    worker = _job_of(world, order)
    world.audit[str(worker.id)] = TEST_RUN
    worker.review_outcome = "LGTM"
    _end(worker, cost=6.0)
    out = await clock.tick()
    assert out["orders"]["evaluating"] == 1 and order.status == "evaluating"
    assert order.evidence["tests"] == [{
        "command": "pytest -q", "exit": 0, "tail": "412 passed",
        "ran": f'bash "{WRAPPER}" pytest -q', "wrapped": True}]
    assert order.evidence["base_sha"] == "abc1234" and order.evidence["review_outcome"] == "LGTM"
    evaluator = _job_of(world, order, "evaluator")
    assert evaluator.kind == "pm-evaluate" and evaluator.payload["desk"]["role"] == "evaluator"
    assert f"Job: {worker.id}" in evaluator.description and "exit 0" in evaluator.description
    assert [(e["role"], e["round"]) for e in order.job_ids] == [("worker", 1), ("evaluator", 1)]


async def test_a_pass_verdict_passes_the_order_and_the_request_is_verifying(world):
    clock = await _clock(world)
    request, order = await _ordered(world)
    worker, evaluator = await _to_evaluating(world, clock, order, cost=6.0)
    _verdict(order, "pass")
    _end(evaluator, cost=2.5)
    out = await clock.tick()
    assert out["orders"]["passed"] == 1 and order.status == "passed"
    assert order.finished_at is not None and float(order.cost_usd_list) == 8.5
    assert request.status == "verifying"
    assert "order_passed" in world.event_names("atlas")


async def test_a_fail_verdict_in_round_one_starts_round_two_with_the_findings_verbatim(world):
    clock = await _clock(world)
    request, order = await _ordered(world)
    _, evaluator = await _to_evaluating(world, clock, order)
    _verdict(order, "fail", ["The chart is empty for week 9 (app/web/standings.py:88)"])
    _end(evaluator)
    out = await clock.tick()
    assert out["orders"]["started"] == 1 and order.status == "running" and order.round == 2
    fix = _job_of(world, order)
    assert fix.payload["desk"]["round"] == 2
    assert "Round 2: the evaluator's findings" in fix.description
    assert "- The chart is empty for week 9 (app/web/standings.py:88)" in fix.description
    assert [(e["role"], e["round"]) for e in order.job_ids] == [
        ("worker", 1), ("evaluator", 1), ("worker", 2)]
    assert request.status == "working"


async def test_a_fail_verdict_in_round_two_fails_the_order(world):
    clock = await _clock(world)
    request, order = await _ordered(world)
    _, evaluator = await _to_evaluating(world, clock, order)
    _verdict(order, "fail", ["Empty chart"])
    _end(evaluator)
    await clock.tick()                                   # round 2 worker
    fix = _job_of(world, order)
    world.audit[str(fix.id)] = TEST_RUN
    _end(fix)
    await clock.tick()                                   # round 2 evaluator
    assert order.status == "evaluating" and order.round == 2
    _verdict(order, "fail", ["Still empty"])
    _end(_job_of(world, order, "evaluator"))
    out = await clock.tick()
    assert out["orders"]["failed"] == 1 and order.status == "failed"
    assert "round 2" in order.evidence["failed_reason"] and order.finished_at is not None
    assert request.status == "working"                   # the manager decides what next
    failed = [e for e in world.events if e.event == "order_failed"]
    assert failed and failed[-1].data["order_id"] == str(order.id)
    out = await clock.tick()
    assert out["orders"] == {"started": 0, "evaluating": 0, "passed": 0, "failed": 0,
                             "cancelled": 0, "held": {}}


async def test_a_worker_killed_by_a_restart_is_retried_once_then_fails_the_order(world):
    # Every deploy restarts the runner and kills whatever is running in it.
    clock = await _clock(world)
    _, order = await _ordered(world)
    await clock.tick()
    first = _job_of(world, order)
    _end(first, "failed", "error", error="Command failed with exit code 143 (exit code: 143)")
    await clock.tick()
    second = _job_of(world, order)
    assert second.id != first.id and order.status == "running" and order.round == 1
    assert [(e["role"], e["round"]) for e in order.job_ids] == [("worker", 1), ("worker", 1)]
    _end(second, "failed", "interrupted")
    out = await clock.tick()
    assert out["orders"]["failed"] == 1 and order.status == "failed"
    assert "twice" in order.evidence["failed_reason"]


async def test_an_evaluator_that_ends_twice_without_a_verdict_fails_the_order(world):
    clock = await _clock(world)
    _, order = await _ordered(world)
    _, first = await _to_evaluating(world, clock, order)
    _end(first)                                          # finished, recorded nothing
    await clock.tick()
    second = _job_of(world, order, "evaluator")
    assert second.id != first.id and order.status == "evaluating"
    _end(second, "failed", "error")
    await clock.tick()
    assert order.status == "failed"
    assert "twice without a verdict" in order.evidence["failed_reason"]


async def test_a_dependent_order_waits_for_its_dependency(world):
    clock = await _clock(world)
    request, first = await _ordered(world, title="First")
    second = await world.create_order("atlas", request.id, dict(
        kind="pm-worker", lane="claude", title="Second", brief=ORDER_BRIEF,
        acceptance=["x"], evaluator="pm-evaluate", depends_on=[str(first.id)]))
    await clock.tick()
    assert first.status == "running" and second.status == "queued" and not second.job_ids
    worker = _job_of(world, first)
    world.audit[str(worker.id)] = TEST_RUN
    _end(worker)
    await clock.tick()
    _verdict(first, "pass")
    _end(_job_of(world, first, "evaluator"))
    await clock.tick()                                   # first passes …
    assert first.status == "passed" and request.status == "working"   # … one order is not all
    await clock.tick()
    assert second.status == "running"


async def test_an_order_someone_else_advanced_is_not_started_twice(world, monkeypatch):
    clock = await _clock(world)
    _, order = await _ordered(world)
    real = world.update_order

    async def lost_the_race(order_id, fields, *, expect_status=None):
        if expect_status == "queued":
            return None                                  # another writer got there first
        return await real(order_id, fields, expect_status=expect_status)

    monkeypatch.setattr(world, "update_order", lost_the_race)
    out = await clock.tick()
    assert out["orders"]["started"] == 0 and not order.job_ids
    assert not [j for j in world.jobs if j.kind == "pm-worker"]


async def test_the_daily_worker_cap_holds_the_next_job_and_says_so(world, monkeypatch):
    monkeypatch.setattr(settings, "desk_worker_jobs_per_day", 1)
    clock = await _clock(world)
    _, first = await _ordered(world, title="First")
    _, second = await _ordered(world, title="Second")
    out = await clock.tick()
    assert first.status == "running" and second.status == "queued"
    assert "1 worker job" in out["orders"]["held"][str(second.id)]
    assert "1 worker job" in second.evidence["held"]
    # another desk has its own count
    _, other = await _ordered(world, desk_id="pickem")
    await clock.tick()
    assert other.status == "running"


async def test_a_paused_claude_window_starts_nothing(world):
    clock = await _clock(world)
    _, order = await _ordered(world)
    world.paused = True
    out = await clock.tick()
    assert order.status == "queued" and "paused" in out["orders"]["held"][str(order.id)]
    world.paused = False
    await clock.tick()
    assert order.status == "running" and "held" not in (order.evidence or {})


async def test_orders_switched_off_advance_nothing(world, monkeypatch):
    clock = await _clock(world)
    _, order = await _ordered(world)
    monkeypatch.setattr(settings, "desk_orders_enabled", False)
    out = await clock.tick()
    assert order.status == "queued" and out["orders"]["started"] == 0
    assert not [j for j in world.jobs if j.kind == "pm-worker"]


async def test_a_failing_order_step_does_not_stop_the_tick(world, monkeypatch):
    clock = await _clock(world)
    await _ordered(world)
    item = await world.create_item("atlas", "request", {"title": "x"}, created_by="owner")

    async def boom(**kwargs):
        raise RuntimeError("orders table on fire")

    monkeypatch.setattr(world, "list_orders", boom)
    out = await clock.tick()
    assert any(e.startswith("orders") for e in out["errors"])
    assert item.check_note                               # the other steps still ran


async def test_a_cancelled_request_takes_its_orders_and_their_jobs_with_it(world):
    clock = await _clock(world)
    request, order = await _ordered(world)
    await clock.tick()
    job = _job_of(world, order)
    job.status = "running"
    request.status = "cancelled"
    out = await clock.tick()
    assert out["orders"]["cancelled"] == 1 and order.status == "cancelled"
    assert world.cancelled_jobs == [(job.id, "desk")]


async def test_cancelling_a_request_from_the_desk_cancels_its_orders_at_once(world):
    clock = await _clock(world)
    request, order = await _ordered(world)
    await clock.tick()
    job = _job_of(world, order)
    await actions.item_action(str(request.id), "cancel")
    assert order.status == "cancelled" and world.cancelled_jobs == [(job.id, "desk")]


async def test_a_worker_that_could_not_be_queued_is_tried_again_next_minute(world, monkeypatch):
    clock = await _clock(world)
    _, order = await _ordered(world)

    class _Dead:
        async def rpush(self, *a, **k):
            raise ConnectionError("redis down")

        async def lpush(self, *a, **k):
            raise ConnectionError("redis down")

        async def llen(self, *a, **k):
            return 0

    live = actions.redis
    monkeypatch.setattr(actions, "redis", _Dead())
    out = await clock.tick()
    assert order.status == "queued" and not order.job_ids and out["orders"]["started"] == 0
    monkeypatch.setattr(actions, "redis", live)
    await clock.tick()
    assert order.status == "running" and len(order.job_ids) == 1


# ── work orders: spend ──────────────────────────────────────────────────────


async def test_a_request_over_its_spend_limit_pauses_as_one_owner_action(world, monkeypatch):
    monkeypatch.setattr(settings, "desk_request_pause_usd", 10.0)
    clock = await _clock(world)
    request, first = await _ordered(world, title="First")
    second = await world.create_order("atlas", request.id, dict(
        kind="pm-worker", lane="claude", title="Second", brief=ORDER_BRIEF,
        acceptance=["x"], evaluator="pm-evaluate", depends_on=[str(first.id)]))
    _worker, evaluator = await _to_evaluating(world, clock, first, cost=12.5)
    await clock.tick()
    cards = [i for i in world.items if i.source_ref == f"desk:spend:{request.id}"]
    assert len(cards) == 1 and cards[0].kind == "owner_action" and cards[0].status == "open"
    assert "$12.50" in cards[0].title and "list-equivalent" in cards[0].title
    assert cards[0].parent_id == request.id
    for field in ("why", "unblocks", "question", "effort"):
        assert getattr(cards[0], field), field
    assert request.status == "needs_owner" and "$12.50" in request.blocked_reason
    # what is already running finishes; nothing NEW starts while the owner decides
    _verdict(first, "pass")
    _end(evaluator)
    await clock.tick()
    await clock.tick()
    assert first.status == "passed" and second.status == "queued"
    assert "spend" in second.evidence["held"]
    assert len([i for i in world.items if i.source_ref == f"desk:spend:{request.id}"]) == 1

    # the owner says go on: the limit moves up by one more step and work resumes
    await actions.approve_spend(str(cards[0].id))
    assert cards[0].status == "approved" and request.status == "working"
    assert float(request.spend_ok_usd) == 22.5 and request.blocked_reason is None
    await clock.tick()
    assert second.status == "running"


async def test_approve_spend_is_only_for_a_spend_card(world):
    await _clock(world)
    other = await world.create_item("atlas", "owner_action", {
        "title": "Rotate the keys", "source_ref": "ctx:40"}, created_by="pm:Ledger")
    with pytest.raises(actions.ActionRefused, match="spend"):
        await actions.approve_spend(str(other.id))


# ── work orders: the words on the board ─────────────────────────────────────


async def test_the_check_note_says_where_the_orders_stand(world):
    clock = await _clock(world)
    request, first = await _ordered(world, title="First")
    await world.create_order("atlas", request.id, dict(
        kind="pm-worker", lane="claude", title="Second", brief=ORDER_BRIEF,
        acceptance=["x"], evaluator="pm-evaluate", depends_on=[str(first.id)]))
    await clock.tick()
    await clock.tick()
    assert request.check_note.startswith("Not delivered: order 1 of 2 running ")
    assert request.check_note.endswith("; order 2 waits on it")
    planned = await world.create_item("atlas", "request", {"title": "Later", "status": "planned"},
                                      created_by="owner")
    await clock.tick()
    assert "switched on" not in planned.check_note and "planned" in planned.check_note


async def test_a_delivered_request_closes_after_seven_days_without_feedback(world):
    clock = await _clock(world)
    old = await world.create_item("atlas", "request", {"title": "Old", "status": "delivered"},
                                  created_by="owner")
    fresh = await world.create_item("atlas", "request", {"title": "Fresh", "status": "delivered"},
                                    created_by="owner")
    old.updated_at = clock.now - timedelta(days=7, minutes=5)
    fresh.updated_at = clock.now - timedelta(days=6, hours=23)
    await clock.tick()
    assert old.status == "closed" and fresh.status == "delivered"
    assert "request_closed_no_feedback" in world.event_names("atlas")


# ── review wakes, backoff, manager health (phase 2) ─────────────────────────


def _review_jobs(world, desk_id="atlas"):
    return [j for j in world.jobs if j.kind == "pm"
            and (j.payload or {}).get("desk", {}).get("desk_id") == desk_id
            and (j.payload or {}).get("desk", {}).get("mode") == "review"]


async def _verifying(world, desk_id="atlas"):
    request = await world.create_item(desk_id, "request", {
        "title": "A chart", "body": "please", "status": "verifying"}, created_by="owner")
    order = await world.create_order(desk_id, request.id, dict(
        kind="pm-worker", title="Add the chart", brief=ORDER_BRIEF, status="passed"))
    return request, order


def _finish_pm(job, clock, status="completed"):
    job.status = status
    job.completed_at = clock.now
    job.error_message = None if status == "completed" else "boom"


async def test_orders_passed_wakes_a_review_once(world):
    clock = await _clock(world)
    request, _ = await _verifying(world)
    out = await clock.tick()
    assert out["reviews"] == ["atlas"]
    (job,) = _review_jobs(world)
    assert job.status == "queued" and job.description.startswith("desk=atlas mode=review")
    assert job.payload["desk"]["triggers"] == [{"item_id": str(request.id),
                                                "why": "orders_passed"}]
    marks = [e for e in world.events if e.event == "review_wake"]
    assert [m.item_id for m in marks] == [request.id] and marks[0].job_id == job.id
    out = await clock.tick()                              # the job is still waiting: no second
    assert out["reviews"] == [] and len(_review_jobs(world)) == 1


async def test_an_unchanged_request_backs_off_then_needs_the_owner_after_three(world):
    clock = await _clock(world)
    request, _ = await _verifying(world)
    waits = []
    for expected_count in (1, 2, 3):
        await clock.tick()
        job = _review_jobs(world)[-1]
        assert job.status == "queued"
        _finish_pm(job, clock)                            # the manager changed nothing
        await clock.tick()
        assert request.unproductive_wakes == expected_count
        if expected_count < 3:
            waits.append((request.next_wake_at - clock.now).total_seconds())
            before = len(_review_jobs(world))
            await clock.tick()                            # inside the backoff: nothing
            assert len(_review_jobs(world)) == before
            clock.now = request.next_wake_at              # … and when it is over, again
    assert waits == [1800.0, 7200.0]
    assert request.status == "needs_owner"
    assert "three" in request.blocked_reason.lower() or request.blocked_reason
    count = len(_review_jobs(world))
    clock.now += timedelta(days=3)
    await clock.tick()
    assert len(_review_jobs(world)) == count              # waking has stopped
    assert "review_gave_up" in world.event_names("atlas")


async def test_a_review_that_changed_something_resets_the_backoff(world):
    clock = await _clock(world)
    request, _ = await _verifying(world)
    await clock.tick()
    job = _review_jobs(world)[-1]
    _finish_pm(job, clock)
    await clock.tick()
    assert request.unproductive_wakes == 1
    clock.now = request.next_wake_at
    await clock.tick()
    job = _review_jobs(world)[-1]
    await world.update_item(request.id, {"status": "delivered"})   # the manager delivered it
    _finish_pm(job, clock)
    await clock.tick()
    assert request.unproductive_wakes == 0 and request.next_wake_at is None


async def test_a_failed_order_wakes_a_review_and_only_once_per_failure(world):
    clock = await _clock(world)
    request = await world.create_item("atlas", "request", {
        "title": "A chart", "body": "please", "status": "working"}, created_by="owner")
    failed = await world.create_order("atlas", request.id, dict(
        kind="pm-worker", title="Add the chart", brief=ORDER_BRIEF, status="failed",
        verdict="fail"))
    # (an hour ago by the wall clock: the fake stamps events with real time,
    # and this test's clock runs a few minutes ahead of it)
    failed.finished_at = clock.now - timedelta(hours=1)
    await clock.tick()
    (job,) = _review_jobs(world)
    assert job.payload["desk"]["triggers"] == [{"item_id": str(request.id), "why": "order_failed"}]
    # the manager re-plans: a new order (that is a change), and the job ends
    await world.create_order("atlas", request.id, dict(
        kind="pm-worker", title="Second try", brief=ORDER_BRIEF, acceptance=["x"],
        evaluator="pm-evaluate"))                         # queued: the tick starts its worker
    _finish_pm(job, clock)
    for _ in range(3):
        await clock.tick()
    assert len(_review_jobs(world)) == 1 and request.unproductive_wakes == 0


async def test_a_request_nobody_ordered_work_for_is_reviewed_after_ten_minutes(world):
    clock = await _clock(world)
    request = await world.create_item("atlas", "request", {
        "title": "A chart", "body": "please", "status": "planned"}, created_by="owner")
    request.created_at = clock.now - timedelta(minutes=5)
    await clock.tick()
    assert _review_jobs(world) == []
    request.created_at = clock.now - timedelta(minutes=11)
    await clock.tick()
    assert _review_jobs(world)[-1].payload["desk"]["triggers"][0]["why"] == "no_orders"


@pytest.mark.parametrize("setup, reason", [
    ("paused", "claude window paused"), ("busy", "queue is busy"),
    ("capped", "daily wake cap reached"), ("budget", "weekly desk budget used"),
])
async def test_review_wakes_respect_pause_queue_cap_and_budget(world, monkeypatch, setup, reason):
    clock = await _clock(world)
    await _verifying(world)
    if setup == "paused":
        world.paused = True
    elif setup == "busy":
        for n in range(8):
            await world.redis.rpush(QUEUE_JOBS, f"other-{n}")
    elif setup == "capped":
        monkeypatch.setattr(settings, "desk_system_wakes_per_day", 0)
    else:
        world.add_job(status="completed", cost_usd_list=41.0, completed_at=clock.now)
    out = await clock.tick()
    assert out["reviews"] == [] and out["review_held"] == {"atlas": reason}
    assert _review_jobs(world) == []


async def test_an_owner_message_still_wakes_a_desk_whose_request_is_backed_off(world):
    clock = await _clock(world)
    request, _ = await _verifying(world)
    request.next_wake_at = clock.now + timedelta(hours=8)
    await clock.tick()
    assert _review_jobs(world) == []
    await actions.post_owner_message("atlas", "any news on the chart?")
    assert _pm_jobs(world)[-1].payload["desk"]["mode"] == "respond"


async def test_three_failed_manager_jobs_pause_it_and_raise_one_urgent_card(world):
    clock = await _clock(world)
    manager = await world.current_manager("atlas")
    for _ in range(3):
        job = world.add_job(status="failed", completed_at=clock.now, error_message="boom",
                            payload={"desk": {"role": "pm", "desk_id": "atlas",
                                              "mode": "respond"}})
        clock.now += timedelta(seconds=1)
        assert job
    await clock.tick()
    assert manager.status == "paused" and manager.failed_streak == 3
    cards = [i for i in world.items if i.source_ref == "desk:pm-health:atlas"]
    assert len(cards) == 1 and cards[0].severity == "high" and cards[0].kind == "owner_action"
    assert manager.name in cards[0].title and "three" in cards[0].title.lower()
    for field in ("why", "unblocks", "effort"):
        assert getattr(cards[0], field), field
    await clock.tick()
    assert len([i for i in world.items if i.source_ref == "desk:pm-health:atlas"]) == 1
    # the owner's Done on that card puts the manager back to work
    await actions.item_action(str(cards[0].id), "done")
    assert manager.status == "active" and manager.failed_streak == 0


# ── milestone 1 review fixes ────────────────────────────────────────────────


def _detach(world, monkeypatch):
    """Make the fake store hand out COPIES of orders and cards, as the real
    store does: a row read before an update no longer shows that update, and
    an update returns a new object. Tests still watch the stored objects."""
    from copy import copy
    real_list, real_get_order, real_get_item = world.list_orders, world.get_order, world.get_item
    real_update_order, real_update_item = world.update_order, world.update_item

    async def list_orders(**kw):
        return [copy(o) for o in await real_list(**kw)]

    async def get_order(order_id):
        found = await real_get_order(order_id)
        return copy(found) if found is not None else None

    async def get_item(item_id):
        found = await real_get_item(item_id)
        return copy(found) if found is not None else None

    async def update_order(order_id, fields, *, expect_status=None):
        done = await real_update_order(order_id, fields, expect_status=expect_status)
        return copy(done) if done is not None else None

    async def update_item(item_id, fields, **kw):
        done = await real_update_item(item_id, fields, **kw)
        return copy(done) if done is not None else None

    for name, fn in (("list_orders", list_orders), ("get_order", get_order),
                     ("get_item", get_item), ("update_order", update_order),
                     ("update_item", update_item)):
        monkeypatch.setattr(world, name, fn)


def _stored(world, row):
    return next(o for o in world.orders if o.id == row.id)


async def test_an_order_runs_to_a_pass_against_a_store_that_returns_copies(world, monkeypatch):
    # The fake mutates rows in place; the real store returns fresh objects. A
    # step that reads `order.status` after its own update passes against the
    # fake and breaks in production.
    clock = await _clock(world)
    request, order = await _ordered(world)
    _detach(world, monkeypatch)
    order = _stored(world, order)
    await clock.tick()
    assert order.status == "running"
    worker = _job_of(world, order)
    world.audit[str(worker.id)] = TEST_RUN
    _end(worker, cost=6.0)
    await clock.tick()
    assert order.status == "evaluating" and order.evidence["tests"]
    _verdict(order, "fail", ["Empty chart"])
    _end(_job_of(world, order, "evaluator"))
    await clock.tick()
    assert order.status == "running" and order.round == 2
    fix = _job_of(world, order)
    world.audit[str(fix.id)] = TEST_RUN
    _end(fix, cost=3.0)
    await clock.tick()
    _verdict(order, "pass")
    _end(_job_of(world, order, "evaluator"), cost=1.0)
    await clock.tick()
    assert order.status == "passed" and float(order.cost_usd_list) == 10.0
    assert request.status == "verifying"


async def test_a_verdict_recorded_after_the_orders_were_read_is_not_overwritten(
        world, monkeypatch):
    # Review M1: the tick lists the orders, then reads their jobs. A verdict
    # that lands in between looked like "the evaluator ended without one".
    clock = await _clock(world)
    _, order = await _ordered(world)
    _, evaluator = await _to_evaluating(world, clock, order)
    _detach(world, monkeypatch)
    order = _stored(world, order)
    real_get_jobs = world.get_jobs

    async def verdict_lands_now(job_ids):
        if order.verdict is None:
            _verdict(order, "pass")
            _end(evaluator)
        return await real_get_jobs(job_ids)

    monkeypatch.setattr(world, "get_jobs", verdict_lands_now)
    await clock.tick()
    assert order.verdict == "pass" and order.evidence["verdict_round"] == 1
    assert len([e for e in order.job_ids if e["role"] == "evaluator"]) == 1    # no second judge
    await clock.tick()
    assert order.status == "passed"


async def test_an_evaluator_retry_does_not_write_the_evidence_back(world, monkeypatch):
    clock = await _clock(world)
    _, order = await _ordered(world)
    _, evaluator = await _to_evaluating(world, clock, order)
    _end(evaluator)                                      # ended, no verdict
    seen = []
    real = world.update_order

    async def spy(order_id, fields, *, expect_status=None):
        seen.append(set(fields))
        return await real(order_id, fields, expect_status=expect_status)

    monkeypatch.setattr(world, "update_order", spy)
    await clock.tick()
    assert order.status == "evaluating"
    assert not [f for f in seen if "evidence" in f and "status" in f]


async def test_a_request_parked_on_the_owner_is_not_moved_to_verifying(world, monkeypatch):
    # Review M5: with the real store the card read at the top of the step no
    # longer showed the pause the same step had just set.
    monkeypatch.setattr(settings, "desk_request_pause_usd", 5.0)
    clock = await _clock(world)
    request, order = await _ordered(world)
    worker, evaluator = await _to_evaluating(world, clock, order, cost=1.0)
    assert request.status == "working"                   # under the limit so far
    _detach(world, monkeypatch)
    order = _stored(world, order)
    worker.cost_usd_list = 9.0                           # the cost is stamped late
    _verdict(order, "pass")
    _end(evaluator)
    await clock.tick()                                   # passes AND crosses the limit
    assert order.status == "passed"
    assert request.status == "needs_owner" and request.blocked_on == "owner"


async def test_a_deploy_order_whose_director_dispatched_nothing_fails(world, monkeypatch):
    # Review F3: the director also "completes" when it stops at its preflight.
    clock = await _clock(world)
    request, order = await _ordered(world, kind="deploy-director", title="Deploy the chart",
                                    brief="Deploy what the first order pushed.",
                                    acceptance=None, evaluator=None)
    await clock.tick()
    director = _job_of(world, order)
    director.result = {"summary": "STOP: the runtime clone has 2 commits not on origin/master"}
    _end(director)
    # Second review: neither of these children is a dispatched deploy. The
    # runner enqueues `_writeback` itself whenever a finished job's checkout is
    # dirty (a director's is production), and a director also dispatches its
    # own verify run.
    world.add_job(kind="_writeback", created_by=f"writeback:{str(director.id)[:8]}",
                  payload={}, parent_job_id=director.id)
    world.add_job(kind="deploy_director", created_by="dispatch-mcp", payload={},
                  parent_job_id=director.id)
    await clock.tick()
    assert order.status == "failed" and "did not dispatch" in order.evidence["failed_reason"]
    assert "runtime clone has 2 commits" in order.evidence["failed_reason"]
    assert request.status == "working"

    request2, order2 = await _ordered(world, kind="deploy-director", title="Deploy again",
                                      brief="Deploy.", acceptance=None, evaluator=None)
    await clock.tick()
    director2 = _job_of(world, order2)
    world.add_job(kind="project-redeploy", status="queued", created_by="dispatch-mcp",
                  payload={"project_slug": "atlas"}, parent_job_id=director2.id)
    _end(director2)
    await clock.tick()
    assert order2.status == "passed"


async def test_a_director_killed_after_dispatching_passes_and_is_not_run_again(world):
    # A server deploy restarts the runner; the director that dispatched it can
    # die with it. A second director would dispatch the same deploy again.
    clock = await _clock(world)
    _, order = await _ordered(world, kind="deploy-director", title="Deploy the chart",
                              brief="Deploy.", acceptance=None, evaluator=None)
    await clock.tick()
    director = _job_of(world, order)
    world.add_job(kind="server_deploy", status="running", created_by="dispatch-mcp",
                  payload={}, parent_job_id=director.id)
    _end(director, "failed", "error", error="Command failed with exit code 143 (exit code: 143)")
    await clock.tick()
    assert order.status == "passed"
    assert len([e for e in order.job_ids if e["role"] == "worker"]) == 1


async def test_a_director_whose_result_is_not_a_mapping_still_fails_cleanly(world):
    clock = await _clock(world)
    _, order = await _ordered(world, kind="deploy-director", title="Deploy the chart",
                              brief="Deploy.", acceptance=None, evaluator=None)
    await clock.tick()
    director = _job_of(world, order)
    director.result = "STOP at preflight"
    _end(director)
    out = await clock.tick()
    assert order.status == "failed" and out["orders"]["failed"] == 1


async def test_a_failed_order_takes_its_dependents_with_it_in_the_same_tick(world):
    # Second review: a tick later, the manager had already been woken for the
    # first failure and was woken a second time for the cascade.
    clock = await _clock(world)
    request, first = await _ordered(world, title="First", max_rounds=1)
    second = await world.create_order("atlas", request.id, dict(
        kind="pm-worker", lane="claude", title="Second", brief=ORDER_BRIEF,
        acceptance=["x"], evaluator="pm-evaluate", depends_on=[str(first.id)]))
    third = await world.create_order("atlas", request.id, dict(
        kind="pm-worker", lane="claude", title="Third", brief=ORDER_BRIEF,
        acceptance=["x"], evaluator="pm-evaluate", depends_on=[str(second.id)]))
    _, evaluator = await _to_evaluating(world, clock, first)
    _verdict(first, "fail", ["Empty chart"])
    _end(evaluator)
    out = await clock.tick()
    assert (first.status, second.status, third.status) == ("failed", "failed", "failed")
    assert out["orders"]["failed"] == 3
    for _ in range(3):
        await clock.tick()
    assert len(_review_jobs(world)) == 1


async def test_an_approval_card_does_not_outlive_its_request(world):
    # Second review: only the owner's Cancel closed them. A request the
    # manager closed, the seven-day close and a thumbs-up all left a deploy
    # card open, with a working Approve button.
    clock = await _clock(world)

    async def request_with_cards(status):
        request = await world.create_item("atlas", "request", {
            "title": f"A {status} request", "status": status}, created_by="owner")
        cards = [await world.create_item("atlas", "owner_action", {
            "title": title, "source_ref": f"{prefix}{request.id}", "parent_id": request.id},
            created_by="tick") for title, prefix in (
                ("Approve deploying atlas", "desk:deploy:"), ("It has cost $26", "desk:spend:"))]
        other = await world.create_item("atlas", "owner_action", {
            "title": "Rotate the keys", "source_ref": f"ctx:{status}", "parent_id": request.id},
            created_by="pm:Ledger")
        return request, cards, other

    closed, closed_cards, closed_other = await request_with_cards("closed")
    delivered, delivered_cards, _ = await request_with_cards("delivered")
    waiting, waiting_cards, _ = await request_with_cards("needs_owner")
    orphan = await world.create_item("atlas", "owner_action", {
        "title": "Approve deploying atlas", "source_ref": f"desk:deploy:{uuid.uuid4()}",
        "parent_id": uuid.uuid4()}, created_by="tick")
    out = await clock.tick()
    assert [c.status for c in closed_cards] == ["dismissed", "dismissed"]
    assert closed_other.status == "open"                 # not an approval card: the manager's
    assert orphan.status == "dismissed"                  # its request no longer exists
    # still the owner's to answer: a delivered request can still be deployed
    assert [c.status for c in delivered_cards + waiting_cards] == ["open"] * 4
    assert out["cards_closed"] == 3
    assert (await clock.tick())["cards_closed"] == 0


async def test_a_same_named_script_in_the_workers_clone_is_not_the_servers_wrapper(world):
    # The tick knows where the server's script is and compares the whole path.
    clock = await _clock(world)
    _, order = await _ordered(world)
    await clock.tick()
    worker = _job_of(world, order)
    world.audit[str(worker.id)] = [
        {"kind": "tool_use", "tool_name": "Bash", "tool_use_id": "t1",
         "input": {"command": "bash /tmp/clone/scripts/desk-test.sh pytest -q"}},
        {"kind": "tool_result", "tool_use_id": "t1",
         "result_preview": "DESK-TEST exit=0 cmd=pytest -q\n412 passed"}]
    _end(worker)
    await clock.tick()
    assert order.status == "evaluating"
    assert [(t["command"], t["wrapped"]) for t in order.evidence["tests"]] == [("pytest -q", False)]
    assert "not one plain call" in _job_of(world, order, "evaluator").description


async def test_the_evaluator_waits_a_little_for_the_second_code_review(world):
    # First real order, 2026-12-04: the worker's job read `completed`, the
    # tick started the evaluator two seconds later, and the independent review
    # of the push stamped "LGTM" half a minute after that. The evaluator was
    # told "not reviewed yet".
    clock = await _clock(world)
    _, order = await _ordered(world)
    await clock.tick()
    worker = _job_of(world, order)
    world.audit[str(worker.id)] = TEST_RUN
    _end(worker)
    worker.completed_at = clock.now                      # it ended this minute
    worker.review_outcome = None
    out = await clock.tick()
    assert order.status == "running" and out["orders"]["evaluating"] == 0    # waiting
    worker.review_outcome = "BLOCKED: the migration drops a column"
    await clock.tick()
    assert order.status == "evaluating"
    assert order.evidence["review_outcome"].startswith("BLOCKED")
    assert "BLOCKED: the migration drops a column" in _job_of(world, order, "evaluator").description


async def test_a_review_that_never_reports_does_not_hold_the_evaluator_for_long(world):
    # A review can be skipped (nothing to diff) or time out: it stamps nothing.
    clock = await _clock(world)
    _, order = await _ordered(world)
    await clock.tick()
    worker = _job_of(world, order)
    world.audit[str(worker.id)] = TEST_RUN
    _end(worker)
    worker.completed_at = clock.now
    worker.review_outcome = None
    waited = 0
    while order.status == "running" and waited < 10:
        await clock.tick()
        waited += 1
    assert order.status == "evaluating" and 2 <= waited <= 4          # about three minutes
    assert "not reviewed yet" in _job_of(world, order, "evaluator").description


async def test_a_worker_that_timed_out_is_retried_once_and_the_retry_is_told(world):
    # Second real request, 2026-12-04: the first worker hit the session limit
    # with nothing pushed, and its retry started from the same brief, blind.
    clock = await _clock(world)
    _, order = await _ordered(world)
    await clock.tick()
    first = _job_of(world, order)
    _end(first, "failed", "timeout", error="Session timed out")
    await clock.tick()
    second = _job_of(world, order)
    assert second.id != first.id and order.status == "running"
    assert "An earlier attempt at this round did not finish" in second.description
    assert "(timeout)" in second.description
    _end(second, "failed", "timeout", error="Session timed out")
    await clock.tick()
    assert order.status == "failed" and "twice (timeout)" in order.evidence["failed_reason"]


async def test_a_retried_fix_round_still_carries_the_evaluators_findings(world):
    # Reviewer: a round-2 worker that was stopped and retried got a brief with
    # no findings at all.
    clock = await _clock(world)
    _, order = await _ordered(world)
    _, evaluator = await _to_evaluating(world, clock, order)
    _verdict(order, "fail", ["The chart is empty for week 9"])
    _end(evaluator)
    await clock.tick()                                   # round 2 starts
    fix = _job_of(world, order)
    assert order.round == 2 and "The chart is empty for week 9" in fix.description
    _end(fix, "failed", "timeout", error="Session timed out")
    await clock.tick()
    retry = _job_of(world, order)
    assert retry.id != fix.id
    assert "The chart is empty for week 9" in retry.description
    assert "An earlier attempt at this round did not finish" in retry.description


async def test_only_so_many_workers_run_at_once(world, monkeypatch):
    # Reviewer: a request with four independent orders could hold every runner
    # slot for 75 minutes, with the managers' replies queued behind them.
    monkeypatch.setattr(settings, "desk_workers_at_once", 2)
    clock = await _clock(world)
    request, first = await _ordered(world, title="First")
    others = [await world.create_order("atlas", request.id, dict(
        kind="pm-worker", lane="claude", title=f"Order {n}", brief=ORDER_BRIEF,
        acceptance=["x"], evaluator="pm-evaluate")) for n in (2, 3)]
    out = await clock.tick()
    assert out["orders"]["started"] == 2
    assert [o.status for o in (first, *others)] == ["running", "running", "queued"]
    assert "2 workers are already running" in others[1].evidence["held"]
    # a deploy takes a minute or two: it neither waits for a slot nor uses one
    deploy = await world.create_order("atlas", request.id, dict(
        kind="deploy-director", lane="claude", title="Deploy it", brief="Deploy."))
    await clock.tick()
    assert deploy.status == "running" and others[1].status == "queued"
    _end(_job_of(world, first))
    await clock.tick()                                   # first → evaluating; a slot is free
    assert others[1].status == "running"


async def test_a_manager_session_that_ran_out_of_turns_is_said_in_the_chat(world):
    # Reviewer: the runner records a session that ran out of turns after
    # writing any text as COMPLETED, so the usual way a long manager session
    # dies said nothing.
    state = TickState()
    now = _now()
    await tick.tick_once(now, state)
    world.add_job(status="completed", terminal_reason="max_turns", completed_at=now,
                  payload={"desk": {"role": "pm", "desk_id": "atlas", "mode": "respond",
                                    "triggers": [{"why": "resort"}]}})
    await tick.tick_once(now, state)
    assert world.messages[-1].author == "system"
    assert world.messages[-1].body.startswith(
        "Ledger ran out of turns before it finished sorting the cards.")
    world.add_job(status="completed", terminal_reason="max_turns", completed_at=now,
                  payload={"desk": {"role": "pm", "desk_id": "atlas", "mode": "intake"}})
    await tick.tick_once(now + timedelta(seconds=60), state)
    assert world.messages[-1].body.startswith(
        "Ledger ran out of turns before it finished the briefing.")
    count = len(world.messages)
    world.add_job(status="completed", terminal_reason="ok", completed_at=now,
                  payload={"desk": {"role": "pm", "desk_id": "atlas", "mode": "intake"}})
    await tick.tick_once(now + timedelta(seconds=120), state)
    assert len(world.messages) == count


async def test_a_request_whose_replanned_orders_all_passed_is_checked_despite_the_old_failure(
        world):
    # Second real request, 2026-12-04: order 1 failed (timeouts), the manager
    # re-planned as two new orders, both passed — and the request stayed
    # `working`, because "every order passed" counted the failure it had
    # already re-planned around. Nothing would have woken the manager for two
    # hours.
    clock = await _clock(world)
    request, first = await _ordered(world, title="Build it")
    first.status = "failed"
    first.finished_at = clock.now - timedelta(minutes=30)
    first.evidence = {"failed_reason": "the worker was stopped from outside twice (timeout)"}
    await clock.tick()                                   # the manager is woken for the failure …
    looked = _review_jobs(world)[-1]
    assert looked.payload["desk"]["triggers"][0]["why"] == "order_failed"
    _finish_pm(looked, clock)                            # … looks, and re-plans:
    replan = await world.create_order("atlas", request.id, dict(
        kind="pm-worker", lane="claude", title="Land the change", brief=ORDER_BRIEF,
        acceptance=["x"], evaluator="pm-evaluate"))
    replan.created_at = clock.now
    _, evaluator = await _to_evaluating(world, clock, replan)
    _verdict(replan, "pass")
    _end(evaluator)
    await clock.tick()
    assert replan.status == "passed" and request.status == "verifying"
    await clock.tick()
    assert _review_jobs(world)[-1].payload["desk"]["triggers"][0]["why"] == "orders_passed"


async def test_a_request_left_working_with_everything_passed_is_picked_up(world):
    # The live case: no order is open any more, so the step that advances
    # open orders never looks at this request again.
    clock = await _clock(world)
    request, first = await _ordered(world, title="Build it")
    first.status = "failed"
    first.finished_at = clock.now - timedelta(minutes=40)
    done = await world.create_order("atlas", request.id, dict(
        kind="pm-worker", lane="claude", title="Land the change", brief=ORDER_BRIEF,
        acceptance=["x"], evaluator="pm-evaluate"))
    done.created_at = clock.now - timedelta(minutes=30)
    done.status, done.finished_at = "passed", clock.now - timedelta(minutes=5)
    assert request.status == "working"
    await clock.tick()
    assert request.status == "verifying"
    # … but a failure nobody has re-planned around is left for the manager
    other, lonely = await _ordered(world, title="Another request")
    lonely.status, lonely.finished_at = "failed", clock.now
    await clock.tick()
    assert other.status == "working"


async def test_a_request_the_owner_sent_back_is_not_flipped_to_being_checked(world):
    # Reviewer: "Not right" reopens a delivered request as `working`. Its old
    # orders have all passed, so the new pass over working requests moved it
    # straight back to `verifying` — a "did I deliver?" wake for work the
    # owner had just rejected.
    clock = await _clock(world)
    request, order = await _ordered(world, title="Add the chart")
    order.status, order.finished_at = "passed", clock.now - timedelta(minutes=30)
    await world.add_delivery("atlas", {"item_id": request.id, "what": "The chart is on the page",
                                       "why": "asked", "source": "request"})
    request.status = "working"                           # the owner said: not right
    for _ in range(3):
        await clock.tick()
    assert request.status == "working" and _review_jobs(world) == []
    # the manager orders the correction; when THAT passes, the request is checked
    fix = await world.create_order("atlas", request.id, dict(
        kind="pm-worker", lane="claude", title="Fix the chart", brief=ORDER_BRIEF,
        acceptance=["x"], evaluator="pm-evaluate"))
    fix.created_at = clock.now + timedelta(seconds=1)
    _, evaluator = await _to_evaluating(world, clock, fix)
    _verdict(fix, "pass")
    _end(evaluator)
    await clock.tick()
    assert fix.status == "passed" and request.status == "verifying"


async def test_an_order_whose_dependency_was_cancelled_fails_and_wakes_a_review(world):
    # Review F4.
    clock = await _clock(world)
    request, first = await _ordered(world, title="First")
    second = await world.create_order("atlas", request.id, dict(
        kind="pm-worker", lane="claude", title="Second", brief=ORDER_BRIEF,
        acceptance=["x"], evaluator="pm-evaluate", depends_on=[str(first.id)]))
    await clock.tick()
    await actions.cancel_order(first, reason="re-briefed", actor="pm:Ledger")
    out = await clock.tick()
    assert second.status == "failed" and "depends on" in second.evidence["failed_reason"]
    assert out["orders"]["failed"] == 1
    await clock.tick()
    assert _review_jobs(world)[-1].payload["desk"]["triggers"][0]["why"] == "order_failed"


async def test_a_manager_that_only_writes_why_it_is_stuck_reaches_three_strikes(world):
    # Review F1: the skill says "write why in blocked_reason". That used to
    # reset the count, so the same request woke its manager for ever.
    clock = await _clock(world)
    request = await world.create_item("atlas", "request", {
        "title": "A chart", "body": "please", "status": "planned"}, created_by="owner")
    request.created_at = clock.now - timedelta(minutes=30)
    for _ in range(3):
        await clock.tick()
        job = _review_jobs(world)[-1]
        await world.update_item(request.id, {"blocked_reason": "nobody has the CBS password"})
        _finish_pm(job, clock)
        await clock.tick()
        if request.next_wake_at is not None:
            clock.now = request.next_wake_at
    assert request.unproductive_wakes == 3 and request.status == "needs_owner"
    assert request.blocked_reason == "nobody has the CBS password"   # the manager's sentence
    count = len(_review_jobs(world))
    clock.now += timedelta(days=2)
    await clock.tick()
    assert len(_review_jobs(world)) == count == 3


async def test_a_review_job_that_did_not_complete_is_not_counted_against_the_request(world):
    # Review M12: a review killed by a deploy's restart changed nothing either.
    clock = await _clock(world)
    request, _ = await _verifying(world)
    await clock.tick()
    _finish_pm(_review_jobs(world)[-1], clock, status="failed")
    await clock.tick()
    assert request.unproductive_wakes == 0 and request.next_wake_at is None


async def test_a_review_wake_does_not_suppress_the_desks_standup(world):
    # Review F6: both wrote `pm_wake_system`, and the standup skipped a desk
    # that had one in the last twenty hours.
    state = TickState()
    now = _now()
    await _briefed_desk_with_activity(world, state, now)
    await world.log_event("atlas", "tick", "pm_wake_system", data={"mode": "review"})
    out = await _collect_tick(now + timedelta(seconds=tick.COLLECT_EVERY_S), state)
    assert out["standups"] == ["atlas"]


async def test_the_tick_cancelling_a_closed_requests_orders_closes_its_approval_cards(world):
    clock = await _clock(world)
    request, order = await _ordered(world)
    card = await world.create_item("atlas", "owner_action", {
        "title": "Approve deploying atlas", "source_ref": f"desk:deploy:{request.id}",
        "parent_id": request.id}, created_by="pm:Ledger")
    await clock.tick()
    request.status = "cancelled"
    await clock.tick()
    assert order.status == "cancelled" and card.status == "dismissed"


def test_a_disabled_tick_has_nothing_to_log():
    # Review M2: with DESK_ENABLED=0 the summary is {"disabled": True}; the
    # loop indexed it and logged a traceback every minute.
    assert tick.busy({"disabled": True}) is False
    assert tick.busy({"orders": {"started": 0, "held": {}}, "alerts": 0}) is False
    assert tick.busy({"orders": {"started": 1, "held": {}}}) is True
    assert tick.busy({"orders": {"started": 0, "held": {}}, "reviews": ["atlas"]}) is True


async def test_a_worker_row_that_never_ran_does_not_use_up_the_daily_cap(world):
    # Review M8: rows cancelled because the queue push failed were counted.
    await _clock(world)
    world.add_job(kind="pm-worker", status="cancelled", started_at=None,
                  payload={"desk": {"role": "worker", "desk_id": "atlas"}})
    world.add_job(kind="pm-worker", status="cancelled", started_at=_now(),
                  payload={"desk": {"role": "worker", "desk_id": "atlas"}})
    world.add_job(kind="pm-worker", status="queued",
                  payload={"desk": {"role": "worker", "desk_id": "atlas"}})
    assert await world.worker_jobs_since("atlas", _now() - timedelta(hours=1)) == 2


# ── phase 1's deferred minors 14 and 16, fixed here ─────────────────────────


async def test_a_collection_that_never_finishes_is_replaced(world):
    state = TickState()
    now = _now()
    world.collect_gate = asyncio.Event()                 # this collection will hang
    await tick.tick_once(now, state)
    hung = state.collect_task
    assert hung is not None and not hung.done()
    await tick.tick_once(now + timedelta(seconds=tick.COLLECT_TIMEOUT_S - 60), state)
    assert state.collect_task is hung                    # still inside its allowance
    world.collect_gate = None
    await tick.tick_once(now + timedelta(seconds=tick.COLLECT_TIMEOUT_S + 60), state)
    await asyncio.sleep(0)
    assert hung.cancelled() or hung.done()
    assert state.collect_task is not hung                # a new one took its place
    await _settle(state)


async def test_a_failed_briefing_is_marked_seen_before_it_is_announced(world, monkeypatch):
    # If the chat line were written first and the mark then failed, the same
    # line would be posted again every minute.
    state = TickState()
    now = _now()
    await tick.tick_once(now, state)
    job = world.add_job(status="failed", completed_at=now, error_message="boom",
                        payload={"desk": {"role": "pm", "desk_id": "atlas", "mode": "intake"}})
    order = []
    real_event, real_message = world.log_event, world.add_message

    async def log_event(desk_id, actor, event, **kw):
        order.append(f"event:{event}")
        return await real_event(desk_id, actor, event, **kw)

    async def add_message(desk_id, author, body, **kw):
        order.append("message")
        return await real_message(desk_id, author, body, **kw)

    monkeypatch.setattr(world, "log_event", log_event)
    monkeypatch.setattr(world, "add_message", add_message)
    await tick.tick_once(now + timedelta(seconds=60), state)
    assert order.index("event:pm_job_seen") < order.index("message")
    assert job.id in await world.event_job_ids("atlas", "pm_job_seen", now - timedelta(days=1))


# ── unanswered owner messages ───────────────────────────────────────────────

async def test_unanswered_message_rewake_caps_at_three(world):
    state = TickState()
    now = _now()
    await tick.tick_once(now, state)
    message = await world.add_message("atlas", "owner", "why did the build fail?")
    message.created_at = now - timedelta(seconds=tick.REWAKE_AFTER_S + 1)

    for attempt in (1, 2, 3):
        out = await tick.tick_once(now + timedelta(minutes=attempt), state)
        assert out["rewoken"] == ["atlas"], attempt
        assert message.wake_attempts == attempt
        job = _pm_jobs(world)[-1]
        assert job.payload["desk"]["mode"] == "respond"
        assert (await world.redis.lrange(QUEUE_JOBS, 0, 0)) == [str(job.id)]   # at the front
        job.status = "failed"                     # the job died without answering

    out = await tick.tick_once(now + timedelta(minutes=4), state)
    assert out["rewoken"] == [] and out["gave_up"] == ["atlas"]
    assert message.answered_at is not None
    system = world.messages[-1]
    assert system.author == "system"
    assert system.body == ("Ledger did not answer after 3 tries. The failed jobs are in "
                           "the activity feed below.")
    assert len(_pm_jobs(world)) == 3

    out = await tick.tick_once(now + timedelta(minutes=5), state)
    assert out["rewoken"] == [] and out["gave_up"] == []
    assert len(_pm_jobs(world)) == 3 and len(world.messages) == 2


async def test_no_rewake_while_pm_in_flight(world):
    state = TickState()
    now = _now()
    await tick.tick_once(now, state)
    message = await world.add_message("atlas", "owner", "hello?")
    message.created_at = now - timedelta(minutes=30)
    world.add_job(status="running", payload=PM_PAYLOAD)
    out = await tick.tick_once(now, state)
    assert out["rewoken"] == [] and message.wake_attempts == 0


async def test_fresh_message_is_left_to_the_api_wake(world):
    state = TickState()
    now = _now()
    await tick.tick_once(now, state)
    await world.add_message("atlas", "owner", "just sent")       # seconds old
    out = await tick.tick_once(now, state)
    assert out["rewoken"] == [] and _pm_jobs(world) == []


# ── standup ─────────────────────────────────────────────────────────────────

def _manager(**over) -> SimpleNamespace:
    base = dict(status="active", last_intake_at=None, last_standup_at=None)
    base.update(over)
    return SimpleNamespace(**base)


def test_standup_due_rules():
    now = _now()
    hours = lambda n: now - timedelta(hours=n)                      # noqa: E731
    due = tick.standup_due
    # never briefed → never
    assert not due(_manager(), last_activity_at=hours(1), now=now)
    # briefed 21 h ago, activity since → due
    assert due(_manager(last_intake_at=hours(21)), last_activity_at=hours(2), now=now)
    # activity since the last standup, but that standup was 5 h ago → not yet
    assert not due(_manager(last_intake_at=hours(90), last_standup_at=hours(5)),
                   last_activity_at=hours(1), now=now)
    # 21 h since the last standup and something happened → due
    assert due(_manager(last_intake_at=hours(90), last_standup_at=hours(21)),
               last_activity_at=hours(3), now=now)
    # nothing happened since → not due, however long it has been
    assert not due(_manager(last_intake_at=hours(90), last_standup_at=hours(40)),
                   last_activity_at=hours(41), now=now)
    assert not due(_manager(last_intake_at=hours(90)), last_activity_at=None, now=now)
    # a later re-intake counts as the reference point
    assert not due(_manager(last_intake_at=hours(2), last_standup_at=hours(40)),
                   last_activity_at=hours(1), now=now)
    # paused manager → never
    assert not due(_manager(status="paused", last_intake_at=hours(30)),
                   last_activity_at=hours(1), now=now)


async def _collect_tick(now, state):
    """A tick on which a collection is due, plus the following one that sees it
    finished and evaluates standups."""
    await tick.tick_once(now, state)
    await _settle(state)
    return await tick.tick_once(now + timedelta(seconds=1), state)


async def _briefed_desk_with_activity(world, state, now):
    await _collect_tick(now, state)                                 # hires, seeds, collects
    manager = await world.current_manager("atlas")
    manager.last_intake_at = now - timedelta(hours=30)
    await world.add_commits([dict(
        desk_id="atlas", repo="atlas", sha="a" * 40, author="A", subject="work",
        body=None, committed_at=now - timedelta(hours=1), job_id=None, order_id=None)])
    return manager


async def test_standup_enqueued_once_per_window(world):
    state = TickState()
    now = _now()
    await _briefed_desk_with_activity(world, state, now)
    out = await _collect_tick(now + timedelta(seconds=tick.COLLECT_EVERY_S), state)
    assert out["standups"] == ["atlas"]
    job = _pm_jobs(world)[-1]
    assert job.payload["desk"]["mode"] == "standup"
    assert job.payload["model"] == "claude-sonnet-4-6"
    # the job failed; the next pass must NOT try again inside the window
    job.status = "failed"
    job.completed_at = _now()
    out = await _collect_tick(now + timedelta(seconds=2 * tick.COLLECT_EVERY_S + 5), state)
    assert out["standups"] == [] and len(_pm_jobs(world)) == 1


async def test_standup_counts_non_desk_jobs_as_activity_but_not_pm_jobs(world):
    state = TickState()
    now = _now()
    await tick.tick_once(now, state)
    manager = await world.current_manager("atlas")
    manager.last_intake_at = now - timedelta(hours=30)
    world.add_job(status="completed", payload=PM_PAYLOAD, created_at=now - timedelta(hours=1),
                  completed_at=now - timedelta(minutes=50))
    out = await _collect_tick(now + timedelta(seconds=tick.COLLECT_EVERY_S), state)
    assert out["standups"] == []                 # a PM job is not project activity
    world.add_job(kind="atlas-build", status="completed", payload={"project_slug": "atlas"},
                  created_by="scheduler", created_at=now - timedelta(hours=1))
    out = await _collect_tick(now + timedelta(seconds=2 * tick.COLLECT_EVERY_S + 5), state)
    assert out["standups"] == ["atlas"]


@pytest.mark.parametrize("setup, reason", [
    ("paused", "claude window paused"),
    ("busy", "queue is busy"),
    ("capped", "daily wake cap reached"),
    ("budget", "weekly desk budget used"),
])
async def test_standup_respects_budget_and_pause(world, monkeypatch, setup, reason):
    state = TickState()
    now = _now()
    await _briefed_desk_with_activity(world, state, now)
    if setup == "paused":
        world.paused = True
    elif setup == "busy":
        await world.redis.rpush(QUEUE_JOBS, *[f"job-{n}" for n in range(8)])
    elif setup == "capped":
        monkeypatch.setattr(settings, "desk_system_wakes_per_day", 0)
    elif setup == "budget":
        world.add_job(status="completed", payload=PM_PAYLOAD, cost_usd_list=41.0,
                      created_at=now - timedelta(days=1), completed_at=now - timedelta(days=1))
    out = await _collect_tick(now + timedelta(seconds=tick.COLLECT_EVERY_S), state)
    assert out["standups"] == [] and out["held"] == {"atlas": reason}
    assert [j for j in _pm_jobs(world) if j.payload["desk"]["mode"] == "standup"] == []


async def test_no_standup_while_a_pm_job_is_in_flight(world):
    state = TickState()
    now = _now()
    await _briefed_desk_with_activity(world, state, now)
    world.add_job(status="running", payload=PM_PAYLOAD)
    out = await _collect_tick(now + timedelta(seconds=tick.COLLECT_EVERY_S), state)
    assert out["standups"] == []


# ── manager bookkeeping ─────────────────────────────────────────────────────

async def test_manager_timestamps_follow_completed_jobs(world):
    state = TickState()
    now = _now()
    await tick.tick_once(now, state)
    manager = await world.current_manager("atlas")
    done_at = now - timedelta(minutes=5)
    intake = world.add_job(status="completed", completed_at=done_at, payload={
        "desk": {"role": "pm", "desk_id": "atlas", "mode": "intake"}})
    out = await tick.tick_once(now, state)
    assert out["seen_jobs"] == 1 and manager.last_intake_at == done_at
    assert manager.last_standup_at is None and manager.failed_streak == 0

    for n in (1, 2):
        world.add_job(status="failed", completed_at=now, payload=PM_PAYLOAD)
        await tick.tick_once(now, state)
        assert manager.failed_streak == n
    await tick.tick_once(now, state)                       # seen once, counted once
    assert manager.failed_streak == 2

    standup_at = now + timedelta(minutes=1)
    world.add_job(status="completed", completed_at=standup_at, payload={
        "desk": {"role": "pm", "desk_id": "atlas", "mode": "standup"}})
    await tick.tick_once(now + timedelta(minutes=2), state)
    assert manager.last_standup_at == standup_at and manager.failed_streak == 0
    assert manager.last_intake_at == done_at
    assert world.event_names("atlas").count("pm_job_seen") == 4
    assert intake.id in {e.job_id for e in world.events if e.event == "pm_job_seen"}


async def test_a_resort_that_died_is_said_in_the_chat(world):
    # Suggestions review: a re-sort has no unanswered message for the re-wake
    # to find, so its failure was silent.
    state = TickState()
    now = _now()
    await tick.tick_once(now, state)
    world.add_job(status="failed", completed_at=now, error_message="error_max_turns: 150",
                  payload={"desk": {"role": "pm", "desk_id": "atlas", "mode": "respond",
                                    "triggers": [{"why": "resort"}]}})
    await tick.tick_once(now, state)
    line = world.messages[-1]
    assert line.author == "system" and line.desk_id == "atlas"
    assert line.body.startswith("Ledger did not finish sorting the cards: error_max_turns: 150.")
    count = len(world.messages)
    # an ordinary failed reply stays with the re-wake: no extra line
    world.add_job(status="failed", completed_at=now, error_message="boom",
                  payload={"desk": {"role": "pm", "desk_id": "atlas", "mode": "respond"}})
    await tick.tick_once(now + timedelta(seconds=60), state)
    assert len(world.messages) == count


async def test_a_failed_intake_or_standup_is_said_in_the_chat(world):
    # Review finding I2: desk jobs send no Telegram card, so a briefing that
    # died must be visible where the owner started it.
    state = TickState()
    now = _now()
    await tick.tick_once(now, state)
    world.add_job(status="failed", completed_at=now, error_message="error_max_turns: 150",
                  payload={"desk": {"role": "pm", "desk_id": "atlas", "mode": "intake"}})
    await tick.tick_once(now, state)
    line = world.messages[-1]
    assert line.author == "system" and line.desk_id == "atlas"
    assert line.body == ("Ledger's briefing did not finish: error_max_turns: 150. "
                         "The session is in the activity feed below.")
    assert line.job_id is not None

    world.add_job(status="failed", completed_at=now, error_message=None,
                  payload={"desk": {"role": "pm", "desk_id": "atlas", "mode": "standup"}})
    await tick.tick_once(now, state)
    assert world.messages[-1].body == (
        "Ledger's daily check did not finish: no error was recorded. "
        "The session is in the activity feed below.")

    # a failed reply is covered by the re-wake and its own "did not answer" line
    count = len(world.messages)
    world.add_job(status="failed", completed_at=now, payload=PM_PAYLOAD)
    await tick.tick_once(now, state)
    assert len(world.messages) == count
    await tick.tick_once(now, state)                      # said once per job
    assert len(world.messages) == count


async def test_a_forged_desk_job_is_not_followed_by_the_tick(world):
    # Review finding C1: same kind and payload, but not created by the Desk.
    state = TickState()
    now = _now()
    await tick.tick_once(now, state)
    manager = await world.current_manager("atlas")
    world.add_job(status="completed", completed_at=now, created_by="dispatch-mcp", payload={
        "desk": {"role": "pm", "desk_id": "atlas", "mode": "intake"}})
    out = await tick.tick_once(now, state)
    assert out["seen_jobs"] == 0 and manager.last_intake_at is None


# ── the loop ────────────────────────────────────────────────────────────────

async def test_loop_survives_a_failing_tick(monkeypatch, caplog):
    calls: list[int] = []
    shutdown = asyncio.Event()

    async def flaky(now, state):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        if len(calls) in (2, 3):
            raise LedgerUnavailable("desk ledger tables are missing")
        if len(calls) >= 5:
            shutdown.set()
        return {}

    monkeypatch.setattr(tick, "tick_once", flaky)
    monkeypatch.setattr(tick, "TICK_SECONDS", 0.01)
    with caplog.at_level("WARNING", logger="src.desk.tick"):
        await asyncio.wait_for(tick.desk_loop(shutdown), timeout=5)
    assert len(calls) >= 5
    text = caplog.text
    assert "desk tick failed (non-fatal)" in text
    assert text.count("the tick is idle until migration 009 runs") == 1   # logged once


async def test_loop_stops_promptly_on_shutdown(monkeypatch):
    async def quiet(now, state):
        return {}

    shutdown = asyncio.Event()
    monkeypatch.setattr(tick, "tick_once", quiet)
    task = asyncio.create_task(tick.desk_loop(shutdown))
    await asyncio.sleep(0.05)
    shutdown.set()
    await asyncio.wait_for(task, timeout=2)


# ── runner hooks ────────────────────────────────────────────────────────────

def _runner_job(payload) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(), kind="pm", description="desk=atlas mode=respond", payload=payload,
        resolved_skill="pm", error_message="boom", project_id=None, task_id=None,
        parent_job_id=None, status="failed", created_by="desk", origin_channel="system",
        origin_ref="desk", origin_thread=None, result=None, terminal_reason="api_error",
        model_served=None, resolved_provider="anthropic", resolved_model="claude-opus-5",
        num_turns=3, started_at=None, completed_at=None)


async def test_a_forged_desk_payload_is_escalated_and_carded_like_any_job(monkeypatch):
    # Review finding C1: a `desk` payload on a job the Desk did not create must
    # not switch off escalation or the Telegram failure card.
    from src.runner import main as runner_main

    job = _runner_job(PM_PAYLOAD)
    job.created_by = "dispatch-mcp"
    job.kind = job.resolved_skill = "atlas-build"
    audits, sent = [], []
    monkeypatch.setattr(runner_main.audit_log, "append",
                        lambda job_id, kind, **kw: audits.append(kind))
    monkeypatch.setattr(runner_main.audit_log, "read", lambda *a, **k: [])

    async def spawned(*a, **k):
        audits.append("enqueued")
        return SimpleNamespace(id=uuid.uuid4())

    class _Scope:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def execute(self, *a, **k):
            return None

    monkeypatch.setattr(runner_main, "enqueue_job", spawned)
    monkeypatch.setattr(runner_main, "session_scope", lambda: _Scope())
    await runner_main._maybe_escalate(job)
    assert "escalation_skipped" not in audits and "enqueued" in audits

    class _DB:
        def __call__(self):
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, model, key):
            return job

    async def record(notice):
        sent.append(notice)

    monkeypatch.setattr(runner_main, "async_session", _DB())
    monkeypatch.setattr(runner_main, "enqueue_notice", record)
    await runner_main._enqueue_job_notice(job.id, "failed")
    assert len(sent) == 1 and sent[0].notice_kind == "job_failed"


async def test_desk_job_is_not_escalated(monkeypatch):
    from src.runner import main as runner_main

    spawned, audits = [], []

    async def no_enqueue(*a, **k):
        spawned.append((a, k))

    monkeypatch.setattr(runner_main, "enqueue_job", no_enqueue)
    monkeypatch.setattr(runner_main.audit_log, "append",
                        lambda job_id, kind, **kw: audits.append((kind, kw)))
    await runner_main._maybe_escalate(_runner_job(PM_PAYLOAD))
    assert spawned == []
    assert audits == [("escalation_skipped", {"reason": "desk job"})]


async def test_desk_job_gets_no_telegram_card(monkeypatch):
    from src.runner import main as runner_main

    job = _runner_job(PM_PAYLOAD)
    sent = []

    class _DB:
        def __call__(self):
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, model, key):
            return job

    async def record(notice):
        sent.append(notice)

    monkeypatch.setattr(runner_main, "async_session", _DB())
    monkeypatch.setattr(runner_main, "enqueue_notice", record)
    await runner_main._enqueue_job_notice(job.id, "failed")
    assert sent == []
    # the same failed job WITHOUT the desk marker still gets its card
    job.payload = {"project_slug": "atlas"}
    await runner_main._enqueue_job_notice(job.id, "failed")
    assert len(sent) == 1 and sent[0].notice_kind == "job_failed"


@pytest.mark.parametrize("role, kind", [("worker", "pm-worker"), ("evaluator", "pm-evaluate")])
async def test_order_jobs_are_not_escalated_and_send_no_telegram_card(monkeypatch, role, kind):
    # The orchestrator owns retries for an order (spec §8): the runner's own
    # chain would run outside the order's rounds and budget.
    from src.runner import main as runner_main

    job = _runner_job({"project_slug": "atlas", "desk": {
        "role": role, "desk_id": "atlas", "order_id": str(uuid.uuid4()), "round": 1}})
    job.kind = job.resolved_skill = kind
    spawned, audits, sent = [], [], []

    async def no_enqueue(*a, **k):
        spawned.append((a, k))

    class _DB:
        def __call__(self):
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, model, key):
            return job

    async def record(notice):
        sent.append(notice)

    monkeypatch.setattr(runner_main, "enqueue_job", no_enqueue)
    monkeypatch.setattr(runner_main.audit_log, "append",
                        lambda job_id, kind, **kw: audits.append((kind, kw)))
    monkeypatch.setattr(runner_main, "async_session", _DB())
    monkeypatch.setattr(runner_main, "enqueue_notice", record)
    await runner_main._maybe_escalate(job)
    await runner_main._enqueue_job_notice(job.id, "failed")
    assert spawned == [] and sent == []
    assert audits == [("escalation_skipped", {"reason": "desk job"})]


def test_runner_starts_the_desk_loop_and_skips_learning_for_desk_jobs():
    import inspect

    from src.runner import main as runner_main

    main_src = inspect.getsource(runner_main.main)
    assert 'asyncio.create_task(desk_loop(_shutdown), name="desk_loop")' in main_src
    src = inspect.getsource(runner_main)
    gate = src.index("is_escalation = bool((job.payload or {}).get(\"escalated_from\"))")
    call = src.index("await maybe_extract_learning(", gate)
    assert "is_desk_job(job.payload, job.created_by)" in src[gate:call]
