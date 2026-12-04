"""
The desk tick — the timer behind "did I deliver the last request? If not,
why not?".

A fifth async task in the runner. Once a minute, with NO model call:

1. first run only: hire a manager for every desk that has none, seed the
   launch cards;
2. every ten minutes: start reading git history into the ledger
   (`collector`) as a BACKGROUND task — a slow or dead network makes git wait
   out its timeouts, and nothing below waits with it;
3. note which `pm` jobs finished since last time (a manager's
   `last_intake_at` / `last_standup_at` / `failed_streak` follow its jobs),
   and say in the chat when a briefing or daily check died;
4. write, in words, the answer to "delivered? if not, why?" on every open
   request;
5. re-wake a manager whose owner message has gone unanswered (the job was
   lost, or died) — three times, then say so in the chat and stop;
6. when a collection has just finished: wake a manager for one standup when
   something happened on its desk since the last one, at most once in twenty
   hours, and only when the Claude window, the queue, the daily cap and the
   weekly budget allow.

Each step is on its own: one that fails is logged and the others still run.

The only thing here that costs anything is a wake, and every wake is one
ordinary queued job. Kill switch: `DESK_ENABLED=0`.

This loop must never end on its own: `runner.main` treats a task that
returns as a crash and restarts the whole runner. Every failure is caught,
logged and retried on the next tick.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from src.config import settings
from src.db import QUEUE_JOBS, redis
from src.desk import actions, collector, rules, store
from src.desk.config import load_desks
from src.desk.store import LedgerUnavailable
from src.desk.tools import job_desk
from src.notify.outbox import build_ops_notice, enqueue_notice
from src.runner import quota

logger = logging.getLogger(__name__)

TICK_SECONDS = 60
COLLECT_EVERY_S = 600          # git history + standup evaluation
NOTE_REFRESH_S = 600           # re-stamp an unchanged check note this often
REWAKE_AFTER_S = 180           # an owner message unanswered this long, with no pm job
MAX_REWAKES = 3
STANDUP_EVERY_H = 20
ALERT_GAP_S = 600           # at least ten minutes between two urgent-card messages
_JOB_LOOKBACK = timedelta(days=3)


_FAILED_WORDS = {"intake": "briefing", "standup": "daily check"}


@dataclass
class TickState:
    last_collect: datetime | None = None
    started: bool = False
    ledger_down_logged: bool = False
    collect_task: asyncio.Task | None = None      # the collection in flight, if any
    last_alert: datetime | None = None            # when the last urgent-card message went out


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def standup_due(manager: Any, *, last_activity_at: datetime | None, now: datetime) -> bool:
    """Pure. A standup is due when the desk has been briefed, something
    happened on it since the manager last looked (intake or standup,
    whichever is later), and that look was at least STANDUP_EVERY_H ago."""
    if manager.status != "active" or manager.last_intake_at is None:
        return False
    looked = [_aware(t) for t in (manager.last_intake_at, manager.last_standup_at)
              if t is not None]
    since = max(looked)
    if last_activity_at is None or _aware(last_activity_at) <= since:
        return False
    return _aware(now) - since >= timedelta(hours=STANDUP_EVERY_H)


# ── Steps ───────────────────────────────────────────────────────────────────


async def _note_finished_pm_jobs(managers: dict[str, Any], now: datetime) -> int:
    """Step 3: follow each manager's finished jobs, once per job."""
    seen_now = 0
    since = now - _JOB_LOOKBACK
    for desk_id, manager in managers.items():
        jobs = await store.latest_pm_jobs(desk_id, since)
        if not jobs:
            continue
        seen = await store.event_job_ids(desk_id, "pm_job_seen", since)
        for job in jobs:
            if job.id in seen:
                continue
            mode = ((job.payload or {}).get("desk") or {}).get("mode")
            if job.status == "completed":
                fields: dict[str, Any] = {"failed_streak": 0}
                finished = job.completed_at or now
                if mode == "intake":
                    fields["last_intake_at"] = finished
                elif mode == "standup":
                    fields["last_standup_at"] = finished
                manager.failed_streak = 0
            else:
                manager.failed_streak = int(manager.failed_streak or 0) + 1
                fields = {"failed_streak": manager.failed_streak}
                if mode in _FAILED_WORDS:
                    # No Telegram card is sent for a desk job, so a briefing
                    # that died has to be said where the owner started it. (A
                    # failed reply is covered by the re-wake below.)
                    error = rules.clip(job.error_message, 200) or "no error was recorded"
                    await store.add_message(
                        desk_id, "system",
                        f"{manager.name}'s {_FAILED_WORDS[mode]} did not finish: {error}. "
                        f"The session is in the activity feed below.", job_id=job.id)
            for key, value in fields.items():
                setattr(manager, key, value)
            await store.update_manager(manager.id, **fields)
            await store.log_event(desk_id, "tick", "pm_job_seen", job_id=job.id,
                                  data={"status": job.status, "mode": mode})
            seen_now += 1
    return seen_now


async def _write_check_notes(managers: dict[str, Any], now: datetime) -> int:
    """Step 4: the answer in words, on every open request."""
    requests = await store.list_items(kinds=["request"], open_only=True, limit=500)
    notes: list[tuple[Any, str]] = []
    for item in requests:
        manager = managers.get(item.desk_id)
        note = rules.check_note(
            item, now=now, orders_enabled=False,
            pm_active=manager is not None and manager.status == "active")
        stale = item.checked_at is None or \
            (_aware(now) - _aware(item.checked_at)).total_seconds() >= NOTE_REFRESH_S
        if note != item.check_note or stale:
            notes.append((item.id, note))
    await store.set_check_notes(notes, now)
    return len(notes)


async def _rewake_unanswered(managers: dict[str, Any],
                             now: datetime) -> tuple[list[str], list[str]]:
    """Step 5: an owner message nobody is working on gets its manager woken
    again; after MAX_REWAKES the chat says so and the tick stops trying."""
    rewoken: list[str] = []
    gave_up: list[str] = []
    by_desk: dict[str, list[Any]] = {}
    for message in await store.unanswered_owner_messages():
        age = (_aware(now) - _aware(message.created_at)).total_seconds()
        if age >= REWAKE_AFTER_S:
            by_desk.setdefault(message.desk_id, []).append(message)
    for desk_id, messages in by_desk.items():
        if await store.pm_jobs_in_flight(desk_id):
            continue
        exhausted = [m for m in messages if m.wake_attempts >= MAX_REWAKES]
        if exhausted:
            manager = managers.get(desk_id)
            name = manager.name if manager is not None else "The manager"
            await store.add_message(
                desk_id, "system",
                f"{name} did not answer after {MAX_REWAKES} tries. The failed jobs are "
                f"in the activity feed below.")
            await store.mark_answered([m.id for m in exhausted], now)
            await store.log_event(desk_id, "tick", "rewake_gave_up",
                                  data={"messages": len(exhausted)})
            gave_up.append(desk_id)
        retry = [m for m in messages if m.wake_attempts < MAX_REWAKES]
        if retry:
            try:
                job = await actions.enqueue_pm(desk_id, "respond", source="owner",
                                               note=retry[0].body, front=True)
            except actions.WakeFailed:
                continue                          # queue unreachable: next tick
            if job is not None:
                await store.bump_wake_attempts([m.id for m in retry])
                rewoken.append(desk_id)
    return rewoken, gave_up


async def _wake_standups(desks: dict[str, Any], managers: dict[str, Any],
                         now: datetime) -> tuple[list[str], dict[str, str]]:
    """Step 6: at most one standup per desk per window, guards permitting."""
    woken: list[str] = []
    held: dict[str, str] = {}
    candidates = [d for d, m in managers.items()
                  if d in desks and m.status == "active" and m.last_intake_at is not None]
    if not candidates:
        return woken, held

    newest_job: dict[str, datetime] = {}
    for job in await store.recent_jobs(now - timedelta(hours=48)):
        if rules.is_desk_job(job.payload, job.created_by):
            continue                              # the office's own jobs are not activity
        desk_id = job_desk(job, desks)
        when = _aware(job.created_at)
        if desk_id not in newest_job or when > newest_job[desk_id]:
            newest_job[desk_id] = when

    guards: dict[str, Any] | None = None
    window_start = now - timedelta(hours=STANDUP_EVERY_H)
    day_start = _aware(now).replace(hour=0, minute=0, second=0, microsecond=0)
    for desk_id in candidates:
        manager = managers[desk_id]
        stamps = [t for t in (await store.last_commit_at(desk_id), newest_job.get(desk_id))
                  if t is not None]
        last_activity = max(_aware(t) for t in stamps) if stamps else None
        if not standup_due(manager, last_activity_at=last_activity, now=now):
            continue
        if await store.pm_jobs_in_flight(desk_id):
            continue
        if await store.count_events(desk_id, "pm_wake_system", window_start):
            continue                              # already tried inside this window
        if guards is None:                        # read once, only when needed
            paused, _reset, _why = await quota.is_paused()
            overhead = await store.desk_overhead_usd(now - timedelta(days=7))
            guards = {
                "paused": bool(paused),
                "queue_depth": int(await redis.llen(QUEUE_JOBS)),
                "overhead_ok": rules.week_overhead_ok(overhead,
                                                      settings.desk_weekly_budget_usd),
            }
        allowed, reason = rules.may_system_wake(
            wakes_today=await store.count_events(desk_id, "pm_wake_system", day_start),
            cap=settings.desk_system_wakes_per_day, **guards)
        if not allowed:
            held[desk_id] = reason
            continue
        if await actions.enqueue_pm(desk_id, "standup", source="system") is not None:
            woken.append(desk_id)
    return woken, held


# ── One tick ────────────────────────────────────────────────────────────────


def _harvest_collection(state: TickState) -> dict[str, int] | None:
    """The result of a background collection that has finished, else None.
    A failed one is logged and forgotten; the next is started on schedule."""
    task = state.collect_task
    if task is None or not task.done():
        return None
    state.collect_task = None
    if task.cancelled():
        return None
    exc = task.exception()
    if exc is None:
        return task.result()
    if isinstance(exc, LedgerUnavailable):
        raise exc
    logger.error("desk collector failed (non-fatal)", exc_info=exc)
    return None


async def tick_once(now: datetime, state: TickState) -> dict[str, Any]:
    """One pass. Returns a small summary (for logs and tests). Raises
    `LedgerUnavailable` when the tables are missing; the loop handles it. Any
    other failure is contained to the step it happened in (`errors`)."""
    if not settings.desk_enabled:
        return {"disabled": True}
    desks = load_desks()
    summary: dict[str, Any] = {"hired": [], "seeded": 0, "collected": None, "seen_jobs": 0,
                               "notes": 0, "rewoken": [], "gave_up": [], "standups": [],
                               "held": {}, "alerts": 0}
    errors: list[str] = []

    async def step(name: str, work) -> Any:
        try:
            return await work()
        except LedgerUnavailable:
            raise
        except Exception as exc:
            logger.exception("desk tick step failed: %s", name)
            errors.append(f"{name}: {type(exc).__name__}")
            return None

    if not state.started:
        async def first_run() -> None:
            summary["hired"] = await actions.ensure_managers(desks)
            summary["seeded"] = await actions.ensure_seed_cards(desks)
            state.started = True
        await step("first run", first_run)

    # Git history: harvest a finished collection, start the next when due.
    # Never awaited here — see the module docstring.
    collected = _harvest_collection(state)
    summary["collected"] = collected
    due = state.last_collect is None or \
        (now - state.last_collect).total_seconds() >= COLLECT_EVERY_S
    if state.collect_task is None and due:
        state.collect_task = asyncio.create_task(
            collector.collect_once(desks), name="desk_collect")
        state.last_collect = now

    summary["alerts"] = await step(
        "alerts", lambda: _alert_needs_you(desks, now, state)) or 0

    listed = await step("managers", store.list_managers)
    if listed is not None:
        managers = {m.desk_id: m for m in listed}
        seen = await step("pm jobs", lambda: _note_finished_pm_jobs(managers, now))
        summary["seen_jobs"] = seen or 0
        notes = await step("check notes", lambda: _write_check_notes(managers, now))
        summary["notes"] = notes or 0
        woke = await step("re-wake", lambda: _rewake_unanswered(managers, now))
        if woke is not None:
            summary["rewoken"], summary["gave_up"] = woke
        if collected is not None:
            stood = await step("standups", lambda: _wake_standups(desks, managers, now))
            if stood is not None:
                summary["standups"], summary["held"] = stood
    if errors:
        summary["errors"] = errors
    return summary


async def _alert_needs_you(desks: dict[str, Any], now: datetime, state: TickState) -> int:
    """One Telegram message for the urgent "Needs you" cards the owner has not
    been told about yet (spec §5.9). Every card is told once, ever: the mark
    is a `rules.ALERT_EVENT` row. Several cards share one message, and two
    messages are at least ALERT_GAP_S apart, so a briefing that raises five
    urgent cards is not five buzzes. Returns how many cards were told.

    "Told" means QUEUED in the outbox: the mark names the notice row
    (`data.notice_id`), and a notice the outbox later gives up on (five
    attempts) is not re-sent. The gap is per runner process: a restart
    forgets it, the marks it does not."""
    if not settings.desk_alerts_enabled:
        return 0
    if state.last_alert is not None and \
            (now - state.last_alert).total_seconds() < ALERT_GAP_S:
        return 0
    items = await store.list_items(kinds=["owner_action"], open_only=True, limit=500)
    due = [i for i in items if i.desk_id in desks and rules.needs_alert(i, now)]
    if not due:
        return 0
    told = await store.alerted_item_ids([i.id for i in due])
    due = sorted((i for i in due if i.id not in told), key=rules.needs_you_key)
    if not due:
        return 0
    text = rules.alert_text([(desks[i.desk_id].label, i) for i in due],
                            base_url=settings.desk_public_url)
    notice = build_ops_notice(kind="desk_needs_you", severity="warn", text=text)
    notice_id = await enqueue_notice(notice)
    if notice_id is None:
        return 0                    # not queued: the next tick tries again
    state.last_alert = now
    for item in due:
        await store.log_event(item.desk_id, "tick", rules.ALERT_EVENT, item_id=item.id,
                              data={"notice_id": str(notice_id)})
    return len(due)


# ── The loop ────────────────────────────────────────────────────────────────


async def desk_loop(shutdown: asyncio.Event) -> None:
    """Runs until `shutdown` is set. Never raises and never returns early."""
    # NB: stdlib logger — %-style arguments only.
    logger.info("desk loop started (tick %ss, enabled=%s)", TICK_SECONDS, settings.desk_enabled)
    state = TickState()
    while not shutdown.is_set():
        try:
            summary = await tick_once(datetime.now(timezone.utc), state)
            state.ledger_down_logged = False
            if any(summary.get(k) for k in ("hired", "seeded", "rewoken", "gave_up",
                                            "standups", "held", "alerts")):
                logger.info("desk tick: %s", {k: v for k, v in summary.items() if v})
        except LedgerUnavailable:
            if not state.ledger_down_logged:
                logger.warning("desk ledger missing; the tick is idle until migration 009 runs")
                state.ledger_down_logged = True
        except Exception:
            logger.exception("desk tick failed (non-fatal)")
        try:
            await asyncio.wait_for(shutdown.wait(), timeout=TICK_SECONDS)
            break                                  # shutdown signaled
        except asyncio.TimeoutError:
            pass                                   # next tick
    if state.collect_task is not None and not state.collect_task.done():
        state.collect_task.cancel()                # git in flight ends on its own timeout
