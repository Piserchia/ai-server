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
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src import audit_log
from src.config import settings
from src.db import QUEUE_JOBS, redis
from src.desk import actions, collector, orders, rules, store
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
COLLECT_TIMEOUT_S = 900     # a git collection still running after this is replaced
_JOB_LOOKBACK = timedelta(days=3)


_FAILED_WORDS = {"intake": "briefing", "standup": "daily check", "review": "check of your request"}


def _is_resort(job: Any) -> bool:
    """Was this manager job the owner's "re-sort your board"?"""
    triggers = ((getattr(job, "payload", None) or {}).get("desk") or {}).get("triggers") or []
    return any(isinstance(t, dict) and t.get("why") == rules.RESORT_TRIGGER for t in triggers)
FAILED_STREAK_PAUSE = 3     # consecutive failed manager jobs before the manager is paused


@dataclass
class TickState:
    last_collect: datetime | None = None
    started: bool = False
    ledger_down_logged: bool = False
    collect_task: asyncio.Task | None = None      # the collection in flight, if any
    last_alert: datetime | None = None            # when the last urgent-card message went out
    collect_started: datetime | None = None       # when the collection in flight began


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
            announce = ""
            if job.status == "completed":
                fields: dict[str, Any] = {"failed_streak": 0}
                finished = job.completed_at or now
                if mode == "intake":
                    fields["last_intake_at"] = finished
                elif mode == "standup":
                    fields["last_standup_at"] = finished
                manager.failed_streak = 0
                if job.terminal_reason == "max_turns":
                    # The runner records a session that ran out of turns after
                    # writing anything as COMPLETED. For work the owner asked
                    # for by a button, that must not pass in silence.
                    what = _FAILED_WORDS.get(mode)
                    if mode == "respond" and _is_resort(job):
                        what = "sorting the cards"
                    if what:
                        article = "" if what == "sorting the cards" else "the "
                        announce = (f"{manager.name} ran out of turns before it finished "
                                    f"{article}{what}. What it had already changed stays "
                                    f"changed; start it again to go on.")
            else:
                manager.failed_streak = int(manager.failed_streak or 0) + 1
                fields = {"failed_streak": manager.failed_streak}
                if mode in _FAILED_WORDS:
                    # No Telegram card is sent for a desk job, so a briefing
                    # that died has to be said where the owner started it. (A
                    # failed reply is covered by the re-wake below.)
                    error = rules.clip(job.error_message, 200) or "no error was recorded"
                    announce = (f"{manager.name}'s {_FAILED_WORDS[mode]} did not finish: "
                                f"{error}. The session is in the activity feed below.")
                elif mode == "respond" and _is_resort(job):
                    # A re-sort has no unanswered message for the re-wake to
                    # find: without this line the owner would never learn that
                    # "X is sorting the cards" ended in nothing.
                    error = rules.clip(job.error_message, 200) or "no error was recorded"
                    announce = (f"{manager.name} did not finish sorting the cards: {error}. "
                                f"Cards it had already changed stay changed; press the "
                                f"button again to go on.")
            for key, value in fields.items():
                setattr(manager, key, value)
            await store.update_manager(manager.id, **fields)
            # Seen FIRST: if the chat line were written first and this mark
            # then failed, the same line would be posted again every minute.
            await store.log_event(desk_id, "tick", "pm_job_seen", job_id=job.id,
                                  data={"status": job.status, "mode": mode})
            if announce:
                await store.add_message(desk_id, "system", announce, job_id=job.id)
            seen_now += 1
    return seen_now


async def _write_check_notes(managers: dict[str, Any], now: datetime) -> int:
    """Step 4: the answer in words, on every open request."""
    requests = await store.list_items(kinds=["request"], open_only=True, limit=500)
    by_item: dict[Any, list[Any]] = {}
    try:
        for order in await store.list_orders(limit=2000):
            by_item.setdefault(order.item_id, []).append(order)
    except LedgerUnavailable:
        raise
    except Exception:
        # The note on a request must not go missing because its orders could
        # not be listed: it is then written without their detail.
        logger.exception("desk: orders could not be listed for the check notes")
    notes: list[tuple[Any, str]] = []
    for item in requests:
        manager = managers.get(item.desk_id)
        note = rules.check_note(
            item, now=now, orders_enabled=bool(settings.desk_orders_enabled),
            pm_active=manager is not None and manager.status == "active",
            order_note=orders.order_note(by_item.get(item.id, []), now))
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
        recent = await store.list_events(desk_id, "pm_wake_system", window_start, limit=50)
        if any((e.data or {}).get("mode") == "standup" for e in recent):
            continue                              # a STANDUP was already tried in this window
            # (a review wake writes the same event and must not suppress it)
        if guards is None:                        # read once, only when needed
            guards = await _system_guards(now)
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
                               "held": {}, "alerts": 0, "closed": 0,
                               "orders": {**_NO_ORDERS, "held": {}},
                               "reviews": [], "review_held": {}, "paused": []}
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
    if (state.collect_task is not None and state.collect_started is not None
            and (now - state.collect_started).total_seconds() >= COLLECT_TIMEOUT_S):
        # A collection whose database call hangs would otherwise never be
        # replaced, and standups (evaluated when one finishes) would stop.
        logger.warning("desk: git collection still running after %ss; replacing it",
                       COLLECT_TIMEOUT_S)
        state.collect_task.cancel()
        state.collect_task = None
    due = state.last_collect is None or \
        (now - state.last_collect).total_seconds() >= COLLECT_EVERY_S
    if state.collect_task is None and due:
        state.collect_task = asyncio.create_task(
            collector.collect_once(desks), name="desk_collect")
        state.last_collect = now
        state.collect_started = now

    summary["alerts"] = await step(
        "alerts", lambda: _alert_needs_you(desks, now, state)) or 0
    advanced = await step("orders", lambda: _advance_orders(desks, now))
    if advanced is not None:
        summary["orders"] = advanced
    if settings.desk_orders_enabled:
        summary["verifying"] = await step("ready requests", _ready_requests) or 0
    summary["closed"] = await step("close delivered", lambda: _close_delivered(now)) or 0
    summary["cards_closed"] = await step("approval cards", _close_stale_approvals) or 0

    listed = await step("managers", store.list_managers)
    if listed is not None:
        managers = {m.desk_id: m for m in listed}
        seen = await step("pm jobs", lambda: _note_finished_pm_jobs(managers, now))
        summary["seen_jobs"] = seen or 0
        summary["paused"] = await step(
            "manager health", lambda: _manager_health(desks, managers)) or []
        await step("review scores", lambda: _score_reviews(managers, now))
        notes = await step("check notes", lambda: _write_check_notes(managers, now))
        summary["notes"] = notes or 0
        woke = await step("re-wake", lambda: _rewake_unanswered(managers, now))
        if woke is not None:
            summary["rewoken"], summary["gave_up"] = woke
        reviewed = await step("reviews", lambda: _wake_reviews(desks, managers, now))
        if reviewed is not None:
            summary["reviews"], summary["review_held"] = reviewed
        if collected is not None:
            stood = await step("standups", lambda: _wake_standups(desks, managers, now))
            if stood is not None:
                summary["standups"], summary["held"] = stood
    if errors:
        summary["errors"] = errors
    return summary


# ── Review wakes, backoff, manager health (spec §5.4 steps 4 and 5) ─────────


async def _system_guards(now: datetime) -> dict[str, Any]:
    paused, _reset, _why = await quota.is_paused()
    overhead = await store.desk_overhead_usd(now - timedelta(days=7))
    return {"paused": bool(paused),
            "queue_depth": int(await redis.llen(QUEUE_JOBS)),
            "overhead_ok": rules.week_overhead_ok(overhead, settings.desk_weekly_budget_usd)}


async def _orders_by_item() -> dict[Any, list[Any]]:
    grouped: dict[Any, list[Any]] = {}
    for order in await store.list_orders(limit=2000):
        grouped.setdefault(order.item_id, []).append(order)
    return grouped


async def _wake_reviews(desks: dict[str, Any], managers: dict[str, Any],
                        now: datetime) -> tuple[list[str], dict[str, str]]:
    """Wake a manager in `review` mode for the requests that need it: all
    orders passed, an order failed, nothing ordered, or stalled. One job per
    desk, behind the same guards as a standup, and never for a request still
    inside its backoff."""
    woken: list[str] = []
    held: dict[str, str] = {}
    if not settings.desk_orders_enabled:
        return woken, held
    requests = await store.list_items(kinds=["request"], open_only=True, limit=500)
    if not requests:
        return woken, held
    orders_of = await _orders_by_item()
    guards: dict[str, Any] | None = None
    day_start = _aware(now).replace(hour=0, minute=0, second=0, microsecond=0)
    by_desk: dict[str, list[Any]] = {}
    for item in requests:
        by_desk.setdefault(item.desk_id, []).append(item)
    for desk_id, items in by_desk.items():
        manager = managers.get(desk_id)
        if desk_id not in desks or manager is None or manager.status != "active":
            continue
        last_review: dict[Any, datetime] = {}
        for event in await store.list_events(desk_id, "review_wake",
                                             now - timedelta(days=30), limit=200):
            if event.item_id is not None and event.item_id not in last_review:
                last_review[event.item_id] = event.created_at      # newest first
        triggers: list[dict[str, str]] = []
        prints: dict[str, str] = {}
        for item in items:
            if item.next_wake_at is not None and _aware(item.next_wake_at) > _aware(now):
                continue
            mine = orders_of.get(item.id, [])
            why = rules.review_triggers(item, mine, now=now,
                                        last_review_at=last_review.get(item.id))
            if why:
                triggers.append({"item_id": str(item.id), "why": why[0]})
                prints[str(item.id)] = rules.review_fingerprint(item, mine)
        if not triggers or await store.pm_jobs_in_flight(desk_id):
            continue
        if guards is None:
            guards = await _system_guards(now)
        allowed, reason = rules.may_system_wake(
            wakes_today=await store.count_events(desk_id, "pm_wake_system", day_start),
            cap=settings.desk_system_wakes_per_day, **guards)
        if not allowed:
            held[desk_id] = reason
            continue
        try:
            job = await actions.enqueue_pm(desk_id, "review", source="system",
                                           triggers=triggers[:12])
        except actions.WakeFailed:
            continue
        if job is None:
            continue
        for trigger in triggers[:12]:
            await store.log_event(desk_id, "tick", "review_wake",
                                  item_id=uuid.UUID(trigger["item_id"]), job_id=job.id,
                                  data={"why": trigger["why"],
                                        "fingerprint": prints[trigger["item_id"]]})
        woken.append(desk_id)
    return woken, held


async def _score_reviews(managers: dict[str, Any], now: datetime) -> int:
    """After a review job ends: did it change the requests it was woken for?
    Unchanged → one more unproductive wake and a longer wait; after
    `rules.MAX_UNPRODUCTIVE` the request goes to the owner and waking stops."""
    scored = 0
    since = now - _JOB_LOOKBACK
    orders_of: dict[Any, list[Any]] | None = None
    for desk_id in managers:
        jobs = [j for j in await store.latest_pm_jobs(desk_id, since)
                if ((j.payload or {}).get("desk") or {}).get("mode") == "review"]
        if not jobs:
            continue
        done = await store.event_job_ids(desk_id, "review_scored", since)
        wakes = await store.list_events(desk_id, "review_wake", since, limit=200)
        for job in jobs:
            if job.id in done:
                continue
            if job.status != "completed":
                # Killed by a restart or failed: it changed nothing, but that
                # says nothing about the request. Not counted.
                await store.log_event(desk_id, "tick", "review_scored", job_id=job.id,
                                      data={"counted": False})
                scored += 1
                continue
            if orders_of is None:
                orders_of = await _orders_by_item()
            for wake in [w for w in wakes if w.job_id == job.id and w.item_id is not None]:
                item = await store.get_item(wake.item_id)
                if item is None or not rules.is_open(item.status):
                    continue
                before = (wake.data or {}).get("fingerprint")
                after = rules.review_fingerprint(item, orders_of.get(item.id, []))
                if before != after:
                    if item.unproductive_wakes or item.next_wake_at is not None:
                        await store.update_item(item.id, {"unproductive_wakes": 0,
                                                          "next_wake_at": None})
                    continue
                count = int(item.unproductive_wakes or 0) + 1
                fields: dict[str, Any] = {"unproductive_wakes": count,
                                          "next_wake_at": rules.next_wake_after(count, now)}
                if count >= rules.MAX_UNPRODUCTIVE:
                    fields.update(
                        status="needs_owner", blocked_on="owner", next_wake_at=None,
                        blocked_reason=item.blocked_reason or (
                            "three checks by the manager changed nothing; tell it what "
                            "to do with this request"))
                    await store.log_event(desk_id, "tick", "review_gave_up", item_id=item.id,
                                          data={"wakes": count})
                await store.update_item(item.id, fields)
            await store.log_event(desk_id, "tick", "review_scored", job_id=job.id)
            scored += 1
    return scored


async def _manager_health(desks: dict[str, Any], managers: dict[str, Any]) -> list[str]:
    """Three failed manager jobs in a row: pause the manager and tell the
    owner, urgently and once. The owner's Done on that card resumes it."""
    paused: list[str] = []
    for desk_id, manager in managers.items():
        if desk_id not in desks or manager.status != "active" \
                or int(manager.failed_streak or 0) < FAILED_STREAK_PAUSE:
            continue
        await store.update_manager(manager.id, status="paused")
        manager.status = "paused"
        ref = f"{actions.PM_HEALTH_PREFIX}{desk_id}"
        if await store.open_item_by_source(desk_id, ref) is None:
            await store.create_item(desk_id, "owner_action", {
                "title": f"{manager.name} has failed three times in a row and is paused",
                "why": (f"{manager.name}'s last three sessions on {desks[desk_id].label} "
                        f"ended in failure, so it has been paused rather than left to "
                        f"burn sessions. While it is paused nothing on this desk is "
                        f"answered, checked or ordered."),
                "unblocks": f"everything on the {desks[desk_id].label} desk",
                "steps": ["Open the three failed sessions in the activity feed and read "
                          "the last error.",
                          "If it is something that has passed (a login lapse, the server "
                          "restarting), press Done here: that puts the manager back to work."],
                "effort": "5 min", "severity": "high", "source": "tick", "source_ref": ref,
            }, created_by="tick")
        await store.log_event(desk_id, "tick", "manager_paused",
                              data={"name": manager.name,
                                    "failed_streak": int(manager.failed_streak or 0)})
        paused.append(desk_id)
    return paused


# ── Work orders: the orchestrator (spec §5.4 step 1) ────────────────────────

_NO_ORDERS: dict[str, Any] = {"started": 0, "evaluating": 0, "passed": 0, "failed": 0,
                              "cancelled": 0, "held": {}}
_SPEND_HOLD = "the request is paused for spend until you say whether to continue"


async def _set_hold(order: Any, reason: str) -> None:
    """Say on the order why it has not started, so the board can show it."""
    if (order.evidence or {}).get("held") != reason:
        await store.update_order(order.id, {"evidence": {**(order.evidence or {}),
                                                         "held": reason}})


async def _spend_hold(item: Any) -> str | None:
    """The reason new work on this request is held for spend, or None. Passing
    the limit raises ONE owner action and parks the request on the owner;
    whatever is already running finishes."""
    ref = f"{rules.SPEND_SOURCE_PREFIX}{item.id}"
    if await store.open_item_by_source(item.desk_id, ref) is not None:
        return _SPEND_HOLD
    spent = await store.worker_spend_usd(item.id)
    limit = float(item.spend_ok_usd or settings.desk_request_pause_usd)
    if spent <= limit:
        return None
    amount = f"${spent:,.2f}"
    await store.create_item(item.desk_id, "owner_action", {
        "title": f"This request has cost {amount} list-equivalent so far — continue?",
        "why": (f"“{rules.clip(item.title, 120)}” has used {amount} of worker sessions at "
                f"list prices — an estimate of subscription use, never a bill — which is "
                f"past its ${limit:,.2f} limit."),
        "unblocks": "the rest of that request's work orders",
        "question": "Keep building it, or stop here?",
        "effort": "1 min", "severity": "normal", "source": "tick", "source_ref": ref,
        "parent_id": item.id,
    }, created_by="tick")
    await store.update_item(item.id, {
        "status": "needs_owner", "blocked_on": "owner",
        "blocked_reason": (f"it has cost {amount} list-equivalent so far; waiting for you "
                           f"to say whether to continue")})
    await store.log_event(item.desk_id, "tick", "request_paused_for_spend", item_id=item.id,
                          data={"spent_usd_list": round(spent, 4), "limit_usd_list": limit})
    return _SPEND_HOLD


async def _start_worker(order: Any, step: orders.Step) -> bool:
    """queued → running, running → running (a retry), or evaluating → running
    with the next round (the fix round). The status is claimed with a guarded
    update BEFORE the job exists, so one step is never performed twice."""
    previous, previous_round = order.status, order.round
    fields: dict[str, Any] = {
        "status": "running",
        "evidence": {k: v for k, v in (order.evidence or {}).items() if k != "held"}}
    if previous == "evaluating":
        fields["round"] = previous_round + 1
    claimed = await store.update_order(order.id, fields, expect_status=previous)
    if claimed is None:
        return False
    try:
        retry = step.action == "retry_worker"
        findings = step.findings
        if retry and not findings and int(claimed.round or 1) > 1:
            # A fix round that is tried again still fixes the same findings.
            findings = tuple(str(f) for f in (claimed.findings or []))
        await actions.enqueue_order_job(
            claimed, role="worker", findings=findings,
            earlier=step.reason if retry else "")
    except actions.WakeFailed:
        await store.update_order(order.id, {"status": previous, "round": previous_round},
                                 expect_status="running")
        return False
    return True


REVIEW_WAIT_S = 180


def _review_pending(worker_job: Any, now: datetime) -> bool:
    """The independent code review of a worker's push runs AFTER its job reads
    `completed` (about half a minute) and then stamps `review_outcome`. Wait
    for it, so the evaluator is shown that verdict — but not for long: a
    review that is skipped (nothing to diff) or times out stamps nothing."""
    if worker_job is None or getattr(worker_job, "review_outcome", None) is not None:
        return False
    done = getattr(worker_job, "completed_at", None)
    return done is not None and (_aware(now) - _aware(done)).total_seconds() < REVIEW_WAIT_S


async def _start_evaluator(order: Any, step: orders.Step, worker_job: Any) -> bool:
    previous = order.status
    evidence = dict(order.evidence or {})
    if step.action == "start_evaluator":
        try:
            events = audit_log.read(str(order.job_id))
        except Exception:
            logger.exception("desk: worker audit log unreadable for order %s",
                             str(order.id)[:8])
            events = []
        evidence.update(orders.evidence_from_audit(
            events, wrapper=str(Path(settings.server_root) / orders.TEST_WRAPPER)))
        evidence["review_outcome"] = getattr(worker_job, "review_outcome", None)
        evidence.pop("held", None)
    fields: dict[str, Any] = {"status": "evaluating"}
    if step.action == "start_evaluator":
        fields["evidence"] = evidence
    # A RETRY writes no evidence back: the copy this function holds may be
    # older than a verdict recorded a moment ago, and would erase it.
    claimed = await store.update_order(order.id, fields, expect_status=previous)
    if claimed is None:
        return False
    try:
        await actions.enqueue_order_job(claimed, role="evaluator")
    except actions.WakeFailed:
        await store.update_order(order.id, {"status": previous}, expect_status="evaluating")
        return False
    return True


async def _finish_order(order: Any, step: orders.Step, now: datetime) -> bool:
    status = "passed" if step.action == "pass" else "failed"
    previous, round_ = order.status, order.round
    jobs = await store.get_jobs([e.get("job") for e in (order.job_ids or []) if e.get("job")])
    cost = round(sum(float(j.cost_usd_list or 0) for j in jobs.values()), 4)
    evidence = dict(order.evidence or {})
    if status == "failed":
        reason = step.reason
        if order.kind in orders.NO_EVALUATOR_KINDS:
            director = jobs.get(order.job_id) if order.job_id else None
            result = getattr(director, "result", None)
            summary = result.get("summary") if isinstance(result, dict) else result
            said = rules.clip(" ".join(str(summary or "").split()), 300)
            if said:
                reason = f"{reason}: {said}"
        evidence["failed_reason"] = reason
    done = await store.update_order(
        order.id, {"status": status, "finished_at": now, "cost_usd_list": cost,
                   "evidence": evidence}, expect_status=previous)
    if done is None:
        return False
    await store.log_event(order.desk_id, "tick", f"order_{status}", item_id=order.item_id,
                          order_id=order.id,
                          data={"order_id": str(order.id), "round": round_,
                                "reason": step.reason, "cost_usd_list": cost})
    return True


async def _advance_orders(desks: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Move every open work order one step: start its worker, hand a finished
    worker to the evaluator, act on a verdict, retry a job that was killed
    from outside. `orders.next_step` decides; this performs. Pure
    bookkeeping: no model is called here."""
    out: dict[str, Any] = {**_NO_ORDERS, "held": {}}
    if not settings.desk_orders_enabled:
        return out
    open_orders = await store.list_orders(open_only=True, limit=500)
    if not open_orders:
        return out
    paused = bool((await quota.is_paused())[0])
    day_start = _aware(now).replace(hour=0, minute=0, second=0, microsecond=0)
    cap = int(settings.desk_worker_jobs_per_day)
    started_today: dict[str, int] = {}
    in_flight: int | None = None        # worker jobs queued or running, over every desk
    by_item: dict[Any, list[Any]] = {}
    for order in open_orders:
        by_item.setdefault(order.item_id, []).append(order)

    for item_id, group in by_item.items():
        item = await store.get_item(item_id)
        if item is None or not rules.is_open(item.status) or order_desk_gone(group, desks):
            why = "the request was removed" if item is None else f"the request is {item.status}"
            for order in group:
                if await actions.cancel_order(order, reason=why, actor="tick") is not None:
                    out["cancelled"] += 1
            if item is not None:
                await actions.close_approval_cards(item.desk_id, item.id)
            continue
        status_of = {str(o.id): o.status for o in await store.list_orders(item_id=item_id)}
        spend_hold = await _spend_hold(item)
        jobs = await store.get_jobs(
            [j for o in group for j in (o.job_id, o.eval_job_id) if j])
        for order in group:
            deps = [status_of.get(str(d)) for d in (order.depends_on or [])]
            worker_job = jobs.get(order.job_id) if order.job_id else None
            dispatched = False
            if (order.kind in orders.NO_EVALUATOR_KINDS and order.status == "running"
                    and worker_job is not None
                    and worker_job.status in ("completed", "failed")):
                # However the director's session ended: a deploy it dispatched
                # went out, and a second director would dispatch it again.
                dispatched = await store.dispatched_deploy(worker_job.id)
            eval_job = jobs.get(order.eval_job_id) if order.eval_job_id else None
            if order.status == "evaluating" and orders.current_verdict(order) is None \
                    and (eval_job is None or eval_job.status not in ("queued", "running")):
                # The orders were read before their jobs. A verdict recorded in
                # between would look like "the evaluator ended without one":
                # read the order again before deciding that.
                order = await store.get_order(order.id) or order
            step = orders.next_step(
                order, worker_job=worker_job, eval_job=eval_job,
                deps_passed=all(s == "passed" for s in deps),
                deps_failed=any(s in ("failed", "cancelled") for s in deps),
                deploy_dispatched=dispatched)
            if step.action in ("start_worker", "retry_worker"):
                if order.desk_id not in started_today:
                    started_today[order.desk_id] = await store.worker_jobs_since(
                        order.desk_id, day_start)
                if in_flight is None:
                    in_flight = await store.workers_in_flight()
                at_once = max(1, int(settings.desk_workers_at_once))
                hold = None
                if paused:
                    hold = "the Claude window is paused"
                elif spend_hold:
                    hold = spend_hold
                elif (step.action == "start_worker" and in_flight >= at_once
                      and order.kind not in orders.NO_EVALUATOR_KINDS):
                    # A retry replaces a job that has just ended; a new start
                    # waits for a slot, so the runner's few slots are never
                    # all held by long worker sessions.
                    hold = (f"{in_flight} worker{'' if in_flight == 1 else 's'} are already "
                            f"running, which is the most the Desk runs at once")
                elif started_today[order.desk_id] >= cap:
                    hold = (f"this desk has started {cap} worker job{'' if cap == 1 else 's'} "
                            f"today, which is the daily limit")
                if hold:
                    out["held"][str(order.id)] = hold
                    await _set_hold(order, hold)
                elif await _start_worker(order, step):
                    out["started"] += 1
                    started_today[order.desk_id] += 1
                    if order.kind not in orders.NO_EVALUATOR_KINDS:
                        in_flight += 1
            elif step.action in ("start_evaluator", "retry_evaluator"):
                if step.action == "start_evaluator" and _review_pending(worker_job, now):
                    continue                    # next tick: its push is still being reviewed
                if await _start_evaluator(order, step, jobs.get(order.job_id)):
                    out["evaluating"] += 1
            elif step.action in ("pass", "fail"):
                if await _finish_order(order, step, now):
                    ended = "passed" if step.action == "pass" else "failed"
                    out[ended] += 1
                    # Seen by the orders after this one in the SAME tick: what
                    # depends on a failed order fails with it now, so the
                    # manager is woken once for the lot, not once per link.
                    status_of[str(order.id)] = ended
    return out


async def _ready_requests() -> int:
    """A `working` request whose orders that still count have all passed
    becomes `verifying`: the manager checks it as a whole (the review wake
    `orders_passed`). "Still count": not cancelled, and not a failure the
    manager has already re-planned around (`orders.ready_to_verify`).

    Its own pass over the open requests, not part of advancing open orders: a
    request can get here with no order open any more, and that step would
    never look at it again. The change is guarded on `working`, so a request
    this same tick parked on the owner for spend is left alone."""
    moved = 0
    for item in await store.list_items(kinds=["request"], open_only=True, limit=500):
        if item.status != "working":
            continue
        rows = await store.list_orders(item_id=item.id)
        if rows and orders.ready_to_verify(
                rows, delivered_at=await store.last_delivery_at(item.id)):
            if await store.update_item(item.id, {"status": "verifying"},
                                       expect_status="working") is not None:
                moved += 1
    return moved


def order_desk_gone(group: list[Any], desks: dict[str, Any]) -> bool:
    """An order whose desk is no longer in desk.yml has nobody to answer for it."""
    return any(order.desk_id not in desks for order in group)


async def _close_stale_approvals() -> int:
    """Dismiss a "go on spending?" / "deploy this?" card whose request is no
    longer open or no longer exists: a request the manager closed, one closed
    after seven days or by a thumbs-up, one cancelled. There is nothing left
    to approve, and Approve is the only button such a card has. One place,
    whichever way the request ended. A DELIVERED request keeps its card: the
    owner may still want that deploy."""
    closed = 0
    for card in await store.list_items(kinds=["owner_action"], open_only=True, limit=500):
        if card.parent_id is None or not rules.is_approval_source(card.source_ref):
            continue
        request = await store.get_item(card.parent_id)
        if request is None or not rules.is_open(request.status):
            await store.update_item(card.id, {"status": "dismissed"})
            await store.log_event(card.desk_id, "tick", "approval_card_closed", item_id=card.id,
                                  data={"request": str(card.parent_id)})
            closed += 1
    return closed


async def _close_delivered(now: datetime) -> int:
    """A delivered request the owner gave no feedback on for
    `rules.DELIVERED_CLOSE_DAYS` days is closed (spec §5.6). A thumbs-up closes
    it at once and a thumbs-down reopens it, so "still delivered" means "no
    feedback"."""
    cutoff = _aware(now) - timedelta(days=rules.DELIVERED_CLOSE_DAYS)
    closed = 0
    for item in await store.list_items(kinds=["request"], open_only=True, limit=500):
        if item.status == "delivered" and _aware(item.updated_at) <= cutoff:
            await store.update_item(item.id, {"status": "closed"})
            await store.log_event(item.desk_id, "tick", "request_closed_no_feedback",
                                  item_id=item.id)
            closed += 1
    return closed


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


_LOG_KEYS = ("hired", "seeded", "rewoken", "gave_up", "standups", "held", "alerts", "closed",
             "cards_closed", "verifying", "reviews", "review_held", "paused")


def busy(summary: dict[str, Any]) -> bool:
    """Is there anything in this tick's summary worth a log line? Pure. A
    disabled tick's summary is just `{"disabled": True}`."""
    return any(summary.get(k) for k in _LOG_KEYS) \
        or any((summary.get("orders") or {}).values())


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
            if busy(summary):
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
