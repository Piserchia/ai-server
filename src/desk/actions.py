"""
What the owner and the tick do to the Desk: hire managers, seed the launch
cards, wake a project manager, post a message, act on a card.

Everything here either writes the ledger through `store` or enqueues a `pm`
job. Nothing here runs a model, reads a repo or restarts anything.

A PM "wake" is one queued job of kind `pm` whose description is
`desk=<id> mode=<mode>` and whose payload names the desk. There is at most
one QUEUED pm job per desk: a second wake while one is waiting is dropped,
because the waiting job will read everything that arrived in the meantime.
A RUNNING job does not block a wake — whatever arrived after it read the
ledger still needs a reader.
"""

from __future__ import annotations

from pathlib import Path
import logging
import uuid
from datetime import timedelta
from typing import Any, Mapping, Sequence

from sqlalchemy.exc import IntegrityError

from src.config import settings
from src.db import QUEUE_JOBS, async_session, redis
from src.desk import orders, rules, store
from src.desk.config import DeskConfigError, DeskSpec, load_desks
from src.gateway.jobs import cancel_job_durable, enqueue_job
from src.models import DeskItem, DeskMessage, Job, JobStatus, utcnow
from src.registry import manifest as manifest_registry

logger = logging.getLogger(__name__)

ITEM_ACTIONS: tuple[str, ...] = (
    "answer", "done", "snooze", "dismiss", "nudge", "cancel", "reopen", "approve")

PM_KIND = "pm"
CREATED_BY = rules.DESK_CREATED_BY     # "desk" → origin_channel "system": no completion DM
PM_HEALTH_PREFIX = "desk:pm-health:"     # the card raised when a manager fails three times
STANDUP_MODEL = "claude-sonnet-4-6"    # spec §5.5: standups run on Sonnet
_NOTE_MAX = 300
_SNOOZE_DEFAULT_DAYS = 3
_SNOOZE_MAX_DAYS = 30
_DISABLED = "The Desk is switched off (DESK_ENABLED=0)."

# Which actions each card kind accepts. `reopen` is checked separately (it
# needs a closed card; every other action needs an open one).
_ALLOWED: dict[str, tuple[str, ...]] = {
    "owner_action": ("answer", "done", "snooze", "dismiss", "reopen", "approve"),
    "request": ("nudge", "cancel", "reopen"),
    "workstream": ("nudge",),
    "proposal": ("approve", "dismiss"),
}
_KIND_WORDS = {"owner_action": "an owner action", "request": "a request",
               "workstream": "a workstream", "proposal": "a proposal"}


class ActionRefused(ValueError):
    """The action cannot be done. The message is shown to the owner as is."""


class NotFound(ActionRefused):
    """No such desk or card."""


class WakeFailed(ActionRefused):
    """The job queue could not be reached, so no manager was woken."""


def _desk(desk_id: str) -> DeskSpec:
    try:
        return load_desks()[desk_id]
    except KeyError:
        raise NotFound(f"There is no desk called `{desk_id}`.") from None
    except DeskConfigError as exc:
        raise ActionRefused(f"desk.yml cannot be read: {exc}") from exc


def _require_enabled() -> None:
    if not settings.desk_enabled:
        raise ActionRefused(_DISABLED)


# ── PM jobs ─────────────────────────────────────────────────────────────────


def pm_job_description(desk: DeskSpec, mode: str, note: str = "") -> str:
    """The job's prompt line. The PM loads everything else with `desk_brief`."""
    base = f"desk={desk.id} mode={mode}"
    note = " ".join((note or "").split())
    return f"{base} — {note[:_NOTE_MAX]}" if note else base


def pm_job_payload(desk: DeskSpec, mode: str, *, model: str | None = None,
                   triggers: Sequence[dict] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"desk": {"role": "pm", "desk_id": desk.id, "mode": mode}}
    if triggers:
        # Why a review wake happened: [{"item_id", "why"}], read back by desk_brief.
        payload["desk"]["triggers"] = [dict(t) for t in triggers]
    if desk.primary:
        # The runner clones this project for the session; a desk with no
        # primary (`platform`) gets a clone of the server repo itself.
        payload["project_slug"] = desk.primary
    if model:
        payload["model"] = model
    return payload


async def enqueue_pm(desk_id: str, mode: str, *, source: str, note: str = "",
                     front: bool = False,
                     triggers: Sequence[dict] | None = None) -> Job | None:
    """Wake the desk's PM: one queued `pm` job. Returns None, enqueuing
    nothing, when the Desk is off, the desk has no active manager, or a pm
    job for the desk is already waiting in the queue.

    `source` is "owner" (a message, an answered card) or "system" (the tick);
    it is recorded in the wake event so the daily system-wake cap can count.
    `front=True` puts the job at the head of the queue (owner messages)."""
    if mode not in rules.PM_MODES:
        raise ValueError(f"unknown pm mode {mode!r}; expected one of {rules.PM_MODES}")
    if source not in ("owner", "system"):
        raise ValueError(f"unknown wake source {source!r}")
    if not settings.desk_enabled:
        return None
    desk = _desk(desk_id)
    manager = await store.current_manager(desk_id)
    if manager is None or manager.status != "active":
        return None
    if any(j.status == JobStatus.queued.value for j in await store.pm_jobs_in_flight(desk_id)):
        return None
    if source == "owner" and await owner_wakes_today(desk_id) >= int(
            settings.desk_owner_wakes_per_day):
        return None                     # saved, not woken: `_owner_says` tells the owner
    if triggers and not note:
        count = len(triggers)
        note = f"{count} request{'' if count == 1 else 's'} to check"
    model = manager.model or (STANDUP_MODEL if mode == "standup" else None)
    job = Job(
        kind=PM_KIND,
        description=pm_job_description(desk, mode, note),
        payload=pm_job_payload(desk, mode, model=model, triggers=triggers),
        status=JobStatus.queued.value,
        created_by=CREATED_BY,
        origin_channel="system",
        origin_ref=CREATED_BY,
    )
    async with async_session() as s:
        s.add(job)
        await s.commit()
        await s.refresh(job)
    try:
        if front:
            await redis.lpush(QUEUE_JOBS, str(job.id))
        else:
            await redis.rpush(QUEUE_JOBS, str(job.id))
    except Exception as exc:
        # The row is committed but nothing will ever pop it. Left `queued` it
        # would count as "a pm job is waiting" and swallow every later wake
        # until the next runner restart — so take it out of play.
        logger.error("desk: queue push failed for pm job %s (%s): %s",
                     str(job.id)[:8], desk_id, exc)
        await _cancel_unqueued(job, "the job queue could not be reached when this was "
                                    "enqueued; it never ran")
        raise WakeFailed(
            f"The job queue could not be reached, so {manager.name} was not woken. "
            f"Nothing is lost; try again in a minute.") from exc
    await store.log_event(desk_id, "owner" if source == "owner" else "tick",
                          f"pm_wake_{source}", job_id=job.id, data={"mode": mode})
    logger.info("desk: woke %s (%s) mode=%s source=%s job=%s",
                manager.name, desk_id, mode, source, str(job.id)[:8])
    return job


def _day_start() -> Any:
    return utcnow().replace(hour=0, minute=0, second=0, microsecond=0)


async def owner_wakes_today(desk_id: str) -> int:
    return await store.count_events(desk_id, "pm_wake_owner", _day_start())


async def _cancel_unqueued(job: Job, reason: str) -> None:
    try:
        async with async_session() as s:
            row = await s.get(Job, job.id)
            if row is not None and row.status == JobStatus.queued.value:
                row.status = JobStatus.cancelled.value
                row.terminal_reason = "interrupted"
                row.error_message = reason
                row.completed_at = utcnow()
                await s.commit()
    except Exception:
        logger.exception("desk: could not cancel unqueued pm job %s", str(job.id)[:8])


# ── Order jobs: the worker and the evaluator of a work order ────────────────


def order_job_payload(desk: DeskSpec, order: Any, role: str) -> dict[str, Any]:
    """`payload.desk` is what makes this a Desk job (with `created_by`): the
    runner then leaves retries, Telegram cards and learning to the Desk."""
    payload: dict[str, Any] = {"desk": {
        "role": role, "desk_id": desk.id, "item_id": str(order.item_id),
        "order_id": str(order.id), "round": int(order.round)}}
    if order.kind not in orders.NO_EVALUATOR_KINDS:
        # A second belt beside the roster loader's check of the skill: the
        # runner lets a payload TIGHTEN isolation (never loosen it), so a
        # worker or evaluator job is in a guarded clone whatever its skill
        # file says by the time it runs.
        payload["isolation"] = "workspace"
    if desk.primary and order.kind not in orders.NO_EVALUATOR_KINDS:
        # A deploy director runs from the server root and reads its target
        # from its description; everything else works in the desk's project.
        payload["project_slug"] = desk.primary
    if role == "worker" and order.kind not in orders.NO_EVALUATOR_KINDS:
        # Longer than the runner's 30-minute default: see settings.
        payload["session_timeout_seconds"] = rules.worker_session_seconds(
            settings.desk_worker_session_s)
    if role == "worker" and getattr(order, "model", None):
        payload["model"] = order.model          # a judge stays on its own pin
    return payload


async def enqueue_order_job(order: Any, *, role: str, findings: Sequence[str] = (),
                            earlier: str = "") -> Job:
    """Create and queue the worker or the evaluator job of `order`, and record
    it on the order (`job_id` / `eval_job_id`, and the `job_ids` history).

    The caller has already moved the order to the status this job belongs to,
    with a guarded update, so two ticks cannot both get here for one step. If
    the queue cannot be reached the job row is cancelled, nothing is recorded
    on the order and `WakeFailed` is raised: the caller puts the status back."""
    if role not in orders.ROLES:
        raise ValueError(f"unknown order job role {role!r}; expected one of {orders.ROLES}")
    desk = _desk(order.desk_id)
    request = await store.get_item(order.item_id)
    title = (request.title if request else "") or ""
    body = (request.body if request else "") or ""
    if role == "worker" and order.kind in orders.NO_EVALUATOR_KINDS:
        if not desk.deploy_target:
            raise ActionRefused(f"desk `{desk.id}` has nothing it can deploy")
        kind = order.kind
        description = orders.deploy_description(desk.deploy_target, order_id=order.id)
    elif role == "worker":
        kind = order.kind
        description = orders.worker_description(
            order, request_title=title, request_body=body, findings=findings,
            test_wrapper=str(Path(settings.server_root) / orders.TEST_WRAPPER),
            minutes=max(1, rules.worker_session_seconds(
                settings.desk_worker_session_s) // 60), earlier=earlier)
    else:
        kind = order.evaluator or orders.DEFAULT_EVALUATOR
        evidence = order.evidence or {}
        description = orders.evaluator_description(
            order, request_title=title, request_body=body, worker_job_id=str(order.job_id),
            evidence=evidence, review_outcome=evidence.get("review_outcome"))
    job = Job(
        kind=kind,
        description=description,
        payload=order_job_payload(desk, order, role),
        status=JobStatus.queued.value,
        created_by=CREATED_BY,
        origin_channel="system",
        origin_ref=CREATED_BY,
    )
    async with async_session() as s:
        s.add(job)
        await s.commit()
        await s.refresh(job)
    try:
        await redis.rpush(QUEUE_JOBS, str(job.id))
    except Exception as exc:
        logger.error("desk: queue push failed for %s job %s of order %s: %s",
                     role, str(job.id)[:8], str(order.id)[:8], exc)
        await _cancel_unqueued(job, "the job queue could not be reached when this was "
                                    "enqueued; it never ran")
        raise WakeFailed("The job queue could not be reached, so the order's "
                         f"{role} was not started. It is tried again in a minute.") from exc
    entry = {"job": str(job.id), "role": role, "round": int(order.round)}
    await store.update_order(order.id, {
        "job_id" if role == "worker" else "eval_job_id": job.id,
        "job_ids": [*(order.job_ids or []), entry]})
    await store.log_event(order.desk_id, "tick", "order_job_enqueued", item_id=order.item_id,
                          order_id=order.id, job_id=job.id,
                          data={"order_id": str(order.id), "role": role,
                                "round": int(order.round)})
    logger.info("desk: order %s round %s: %s job %s (%s)", str(order.id)[:8], order.round,
                role, str(job.id)[:8], kind)
    return job


async def cancel_order(order: Any, *, reason: str, actor: str) -> Any | None:
    """Cancel an open order and whatever job of it is still alive. Returns the
    cancelled order, or None when it was no longer open (the tick or another
    cancel got there first — nothing is changed then)."""
    if order.status not in orders.ORDER_OPEN:
        return None
    evidence = {**(order.evidence or {}), "cancel_reason": rules.clip(reason, 500) or ""}
    updated = await store.update_order(
        order.id, {"status": "cancelled", "finished_at": utcnow(), "evidence": evidence},
        expect_status=order.status)
    if updated is None:
        return None
    live = [j for j in (await store.get_jobs(
        [order.job_id, order.eval_job_id])).values()
        if j.status in ("queued", "deferred", "running", "awaiting_user")]
    for job in live:
        try:
            await cancel_job_durable(job, stage="desk")
        except Exception:
            # The order is cancelled either way; a job that outlives it is
            # ignored by the tick (the order is terminal) and ends on its own.
            logger.exception("desk: could not cancel job %s of order %s",
                             str(job.id)[:8], str(order.id)[:8])
    await store.log_event(order.desk_id, actor, "order_cancelled", item_id=order.item_id,
                          order_id=order.id, data={"order_id": str(order.id),
                                                   "reason": evidence["cancel_reason"],
                                                   "jobs_cancelled": len(live)})
    return updated


async def delivery_feedback(delivery_id: Any, value: Any, note: str | None = None) -> Any:
    """The owner's thumbs on a delivery. Up closes the request it delivered.
    Down reopens that request, tells the manager why in the chat (which wakes
    it), and is counted against the evaluator that passed the work."""
    _require_enabled()
    if value not in (1, -1) or isinstance(value, bool):
        raise ActionRefused("Feedback is either good (1) or not right (-1).")
    try:
        key = uuid.UUID(str(delivery_id))
    except ValueError:
        raise NotFound("There is no such delivery.") from None
    delivery = await store.get_delivery(key)
    if delivery is None:
        raise NotFound("There is no such delivery.")
    note = rules.clip(note, 1000)
    updated = await store.set_delivery_feedback(key, value, note, utcnow())
    request = await store.get_item(delivery.item_id) if delivery.item_id else None
    if request is not None and request.kind != "request":
        request = None
    await store.log_event(delivery.desk_id, "owner", "owner_feedback",
                          item_id=delivery.item_id,
                          data={"delivery_id": str(key), "value": value})
    if value == 1:
        if request is not None and request.status == "delivered":
            await store.update_item(request.id, {"status": "closed"})
        return updated or delivery
    if request is not None and request.status in ("delivered", "closed"):
        await store.update_item(request.id, {"status": "working", "unproductive_wakes": 0,
                                             "next_wake_at": None})
        evaluators = [e.get("job") for o in await store.list_orders(item_id=request.id)
                      for e in (o.job_ids or []) if e.get("role") == "evaluator"]
        # The evaluator passed work the owner says is not right: a miss. The
        # lesson it becomes is phase 3; the fact is recorded now.
        await store.log_event(delivery.desk_id, "owner", "evaluator_miss", item_id=request.id,
                              data={"delivery_id": str(key), "evaluator_jobs": evaluators})
    what = rules.clip(" ".join(str(delivery.what or "").split()), 160) or "a delivery"
    await _owner_says(delivery.desk_id, f"Not right: {what}" + (f" — {note}" if note else ""),
                      item_id=delivery.item_id)
    return updated or delivery


def deploy_autonomy(desk: DeskSpec) -> str | None:
    """How this desk's project may be deployed, from the project's own
    manifest: `gated-auto` (an order may deploy it), `human-approval` or
    `manual-only` (only the owner may), `not-deployable`, or `unknown` when
    the manifest is missing or unreadable — which is treated as "ask the
    owner". None when the desk has no deploy target at all.

    This is the Desk's own check. The runner's deploy gate classifies a job
    the Desk creates as human-triggered (spec §12), so it would let a Desk
    deploy through on a `human-approval` project."""
    target = desk.deploy_target
    if not target:
        return None
    if desk.deploy_approval == "owner":
        # The Desk's own, stricter rule: kept in desk.yml because a worker
        # can edit a project's manifest and an order must not be able to
        # loosen the rule it is checked against.
        return "human-approval"
    if target == "server":
        return "gated-auto"
    path = settings.projects_dir / target / "manifest.yml"
    if not path.exists():
        return "unknown"
    try:
        delivery = manifest_registry.load(path).delivery
        if not delivery.deployable:
            return "not-deployable"
        return str(delivery.deploy.autonomy)
    except Exception:
        logger.exception("desk: manifest of %s could not be read", target)
        return "unknown"


async def approve_deploy(card_id: Any) -> DeskItem:
    """The owner approves deploying a request's work on a project that deploys
    only with their say-so. The deploy is enqueued as the OWNER's job
    (`created_by="web"`), not the Desk's: it is their act, its result comes
    back to them like any job they start, and no agent can reach this."""
    _require_enabled()
    try:
        card = await store.get_item(uuid.UUID(str(card_id)))
    except ValueError:
        card = None
    if card is None:
        raise NotFound("There is no such card.")
    if (card.kind != "owner_action" or not rules.is_open(card.status) or not card.parent_id
            or not str(card.source_ref or "").startswith(rules.DEPLOY_SOURCE_PREFIX)):
        raise ActionRefused("That card is not an open deploy question.")
    desk = _desk(card.desk_id)
    if not desk.deploy_target:
        raise ActionRefused("This desk has nothing it can deploy.")
    request = await store.get_item(card.parent_id)
    title = (request.title if request is not None else card.title) or ""
    job = await enqueue_job(orders.deploy_description(desk.deploy_target),
                            kind="deploy-director", created_by="web")
    updated = await store.update_item(card.id, {"status": "approved"})
    if request is not None and request.status == "needs_owner":
        await store.update_item(request.id, {"status": "working", "blocked_on": None,
                                             "blocked_reason": None})
    await store.log_event(card.desk_id, "owner", "owner_approve_deploy",
                          item_id=card.parent_id, job_id=job.id,
                          data={"target": desk.deploy_target})
    await _owner_says(card.desk_id, f"Approved: deploy {desk.deploy_target} for “{title}”",
                      item_id=card.parent_id)
    return updated or card


async def approve_proposal(item: Any, report: dict | None = None) -> DeskItem:
    """The owner's yes to a suggestion. The card closes as `approved`, and the
    yes is said to the manager as ONE owner chat line about that card
    (`rules.proposal_line`), which wakes it at the front of the queue. The
    manager then records the request and orders the work exactly as it would
    for a typed request: an approval gives it no power it did not have.

    `report`, when given, receives `manager: {manager, woken, why_not}`: what
    the wake actually did, so the page never says "is on it" of a manager that
    was not woken (`why_not`: paused, limit, none, queue). The line is stored
    either way and read at the manager's next wake."""
    _desk(item.desk_id)              # a desk that is gone: say so before anything changes
    # ONE guarded step mints the yes: of two presses that both read the card
    # open (Home and the project page both show it), exactly one gets here.
    approved = await store.update_item(item.id, {"status": "approved"}, expect_status="open")
    if approved is None:
        current = await store.get_item(item.id)
        raise ActionRefused(
            f"This card is already {current.status if current is not None else 'gone'}.")
    # The line is built from the card AS APPROVED: a reword that landed between
    # the page's read and this write is what was approved, and the manager can
    # only turn a line that matches the card into a request.
    line = rules.proposal_line(approved)
    try:
        await store.add_message(approved.desk_id, "owner", line, item_id=approved.id)
    except Exception:
        # ONLY when the line could not be stored: an approved card with no
        # line could never reach the manager, and could not be approved again.
        await store.update_item(item.id, {"status": "open"}, expect_status="approved")
        raise
    # From here the yes is on record and nothing below may undo it: an open
    # card beside a stored yes would let a second press make a second request.
    state: dict[str, Any] = {"manager": None, "woken": False, "why_not": "queue"}
    try:
        state = await _wake_report(approved.desk_id, line)
        await store.log_event(approved.desk_id, "owner", "proposal_approved",
                              item_id=approved.id, data={"title": approved.title})
    except Exception:
        logger.exception("desk: suggestion %s is approved and its line stored, but the "
                         "wake or its event failed; the tick re-wakes the manager for "
                         "an unanswered owner message", str(approved.id)[:8])
    if report is not None:
        report["manager"] = state
    return approved


async def _wake_report(desk_id: str, body: str) -> dict[str, Any]:
    """Wake the manager for a stored owner line and say what that did."""
    manager = await store.current_manager(desk_id)
    name = manager.name if manager is not None else None
    active = manager is not None and manager.status == "active"
    waiting = any(j.status == JobStatus.queued.value
                  for j in await store.pm_jobs_in_flight(desk_id))
    capped = await owner_wakes_today(desk_id) >= int(settings.desk_owner_wakes_per_day)
    job = await _wake_for_owner(desk_id, body)
    if job is not None or (active and waiting):
        # A job already WAITING has not read its brief yet and will see the
        # line; one already running has, so it does not count.
        return {"manager": name, "woken": True, "why_not": None}
    why = "none" if manager is None else "paused" if not active else "limit" if capped \
        else "queue"
    return {"manager": name, "woken": False, "why_not": why}


async def close_approval_cards(desk_id: str, request_id: Any) -> int:
    """Dismiss the open "go on spending?" / "deploy this?" cards of a request
    that has been cancelled or closed: there is nothing left to approve, and a
    card whose only working button is Approve must not outlive its request."""
    closed = 0
    for card in await store.list_items(desk_id=desk_id, kinds=["owner_action"],
                                       open_only=True, limit=500):
        if card.parent_id == request_id and rules.is_approval_source(card.source_ref):
            await store.update_item(card.id, {"status": "dismissed"})
            closed += 1
    return closed


async def approve_spend(card_id: Any) -> DeskItem:
    """The owner says a request that passed its spend limit may go on: the
    limit moves to what it has spent so far plus one more step, the question
    is closed and the request goes back to work."""
    _require_enabled()
    try:
        card = await store.get_item(uuid.UUID(str(card_id)))
    except ValueError:
        card = None
    if card is None:
        raise NotFound("There is no such card.")
    if (card.kind != "owner_action" or not rules.is_open(card.status) or not card.parent_id
            or not str(card.source_ref or "").startswith(rules.SPEND_SOURCE_PREFIX)):
        raise ActionRefused("That card is not an open spend question.")
    request = await store.get_item(card.parent_id)
    if request is None:
        raise NotFound("The request this was about is gone.")
    spent = await store.worker_spend_usd(request.id)
    allowance = round(spent + float(settings.desk_request_pause_usd), 4)
    fields: dict[str, Any] = {"spend_ok_usd": allowance}
    if request.status == "needs_owner":
        fields.update(status="working", blocked_on=None, blocked_reason=None)
    await store.update_item(request.id, fields)
    updated = await store.update_item(card.id, {"status": "approved"})
    await store.log_event(card.desk_id, "owner", "owner_approve_spend", item_id=request.id,
                          data={"spent_usd_list": round(spent, 4),
                                "allowed_usd_list": allowance})
    return updated or card


async def request_intake(desk_id: str) -> Job | None:
    """The owner asks the desk's PM to read the project from scratch."""
    _require_enabled()
    _desk(desk_id)
    manager = await store.current_manager(desk_id)
    if manager is None:
        raise ActionRefused("This desk has no manager yet.")
    if manager.status != "active":
        raise ActionRefused(f"{manager.name} is paused.")
    if await store.pm_jobs_in_flight(desk_id):
        raise ActionRefused(f"{manager.name} is already working — wait for that to finish.")
    return await enqueue_pm(desk_id, "intake", source="owner")


async def request_resort(desk_id: str) -> Job | None:
    """The owner asks the desk's manager to go through its open owner actions
    and sort each into: only the owner can do it (kept, with exact steps), a
    decision (made a one-line question), or work the desk can do itself (a
    suggestion replaces it). An ordinary `respond` wake on the manager's own
    model, with the reason in `payload.desk.triggers` where `desk_brief`
    shows it."""
    _require_enabled()
    _desk(desk_id)
    manager = await store.current_manager(desk_id)
    if manager is None:
        raise ActionRefused("This desk has no manager yet.")
    if manager.status != "active":
        raise ActionRefused(f"{manager.name} is paused.")
    if await store.pm_jobs_in_flight(desk_id):
        raise ActionRefused(f"{manager.name} is already working — wait for that to finish.")
    cap = int(settings.desk_owner_wakes_per_day)
    if await owner_wakes_today(desk_id) >= cap:
        raise ActionRefused(f"{manager.name} has been woken {cap} times today, which is the "
                            f"daily limit. Try again tomorrow.")
    job = await enqueue_pm(desk_id, "respond", source="owner", note=rules.RESORT_NOTE,
                           triggers=[{"why": rules.RESORT_TRIGGER}])
    if job is not None:
        await store.log_event(desk_id, "owner", "resort_requested", job_id=job.id)
    return job


# ── Hiring and seeding (first tick) ─────────────────────────────────────────


async def ensure_managers(desks: Mapping[str, DeskSpec]) -> list[str]:
    """Hire generation 1 for every desk that has never had a manager. A desk
    whose manager was fired is left alone: rehiring is the owner's act."""
    ever = {m.desk_id for m in await store.list_managers(include_fired=True)}
    hired: list[str] = []
    for desk in desks.values():
        if desk.id in ever:
            continue
        try:
            await store.hire_manager(desk.id, desk.pm.name, desk.pm.voice)
        except IntegrityError:
            continue                    # the other process hired first
        await store.log_event(desk.id, "system", "manager_hired",
                              data={"name": desk.pm.name, "generation": 1})
        hired.append(desk.id)
    return hired


async def ensure_seed_cards(desks: Mapping[str, DeskSpec]) -> int:
    """Create each launch card of `desk.yml` once. A card the owner already
    closed is not brought back."""
    created = 0
    for desk in desks.values():
        if not desk.seed:
            continue
        existing = {i.source_ref for i in await store.list_items(
            desk_id=desk.id, kinds=["owner_action"], open_only=False, limit=500)}
        for card in desk.seed:
            if card.source_ref in existing:
                continue
            await store.create_item(desk.id, card.kind, {
                "title": rules.clip(card.title, rules.MAX_TITLE),
                "why": card.why, "unblocks": card.unblocks or None,
                "steps": list(card.steps), "effort": card.effort,
                "severity": card.severity, "source": "seed", "source_ref": card.source_ref,
            }, created_by="seed")
            created += 1
    return created


# ── The owner's side of the chat ────────────────────────────────────────────


async def _wake_for_owner(desk_id: str, body: str) -> Job | None:
    """Wake the manager for something the owner just said (already stored).
    Returns the job, or None when no new job was queued: the manager is
    paused, the day's owner wakes are used up (said once a day in the chat),
    one is already waiting, or the queue could not be reached."""
    cap = int(settings.desk_owner_wakes_per_day)
    if await owner_wakes_today(desk_id) >= cap \
            and not await store.count_events(desk_id, "owner_wake_capped", _day_start()):
        # Said once a day, in the chat where the message was typed.
        manager = await store.current_manager(desk_id)
        name = manager.name if manager is not None else "The manager"
        await store.add_message(
            desk_id, "system",
            f"{name} has been woken {cap} times today, which is the daily limit. Your "
            f"message is saved and will be answered at the next check, or tomorrow.")
        await store.log_event(desk_id, "system", "owner_wake_capped", data={"cap": cap})
    try:
        return await enqueue_pm(desk_id, "respond", source="owner", note=body, front=True)
    except WakeFailed:
        # The message is saved and still unanswered: the tick wakes the
        # manager for it as soon as the queue is reachable again.
        logger.warning("desk: an owner message was saved but %s was not woken "
                       "(queue unreachable)", desk_id)
        return None


async def _owner_says(desk_id: str, body: str, *, item_id: Any = None) -> DeskMessage:
    message = await store.add_message(desk_id, "owner", body, item_id=item_id)
    await _wake_for_owner(desk_id, body)
    return message


async def post_owner_message(desk_id: str, body: str) -> DeskMessage:
    """Store the owner's message and wake the PM at the front of the queue.
    The message is kept even when no PM can be woken (paused, none hired)."""
    _require_enabled()
    _desk(desk_id)
    text = (body or "").strip()
    if not text:
        raise ActionRefused("The message is empty.")
    if len(text) > rules.MAX_BODY:
        raise ActionRefused(
            f"The message is {len(text):,} characters; the limit is {rules.MAX_BODY:,}.")
    return await _owner_says(desk_id, text)


# ── Cards ───────────────────────────────────────────────────────────────────


async def item_action(item_id: str, action: str, *, answer: str | None = None,
                      days: int | None = None, report: dict | None = None) -> DeskItem:
    """One click on a card. Raises NotFound / ActionRefused with a sentence.
    `report`, when given, receives extras the page shows (today: for an
    approved suggestion, whether its manager was woken)."""
    _require_enabled()
    try:
        key = uuid.UUID(str(item_id))
    except ValueError:
        raise NotFound("There is no such card.") from None
    item = await store.get_item(key)
    if item is None:
        raise NotFound("There is no such card.")
    if action not in ITEM_ACTIONS:
        raise ActionRefused(f"unknown action `{action}`")
    if action not in _ALLOWED.get(item.kind, ()):
        raise ActionRefused(f"{action} is not available for {_KIND_WORDS[item.kind]}")

    is_open = rules.is_open(item.status)
    if action == "approve":
        # Three cards carry an approval, and each is the owner's alone: a
        # manager's suggestion, "go on spending" and "deploy this". None has
        # a tool an agent holds.
        if not is_open:
            raise ActionRefused(f"This card is already {item.status}.")
        if item.kind == "proposal":
            return await approve_proposal(item, report)
        ref = str(item.source_ref or "")
        if ref.startswith(rules.SPEND_SOURCE_PREFIX):
            return await approve_spend(key)
        if ref.startswith(rules.DEPLOY_SOURCE_PREFIX):
            return await approve_deploy(key)
        raise ActionRefused("There is nothing to approve on this card.")
    if action == "reopen":
        if is_open:
            raise ActionRefused("This card is still open.")
        fields: dict[str, Any] = {"status": "open", "snoozed_until": None}
    elif not is_open:
        raise ActionRefused(f"This card is already {item.status}.")
    elif action == "answer":
        text = (answer or "").strip()
        if not text:
            raise ActionRefused("Type an answer first.")
        fields = {"answer": rules.clip(text, rules.MAX_BODY), "status": "done"}
    elif action == "done":
        fields = {"status": "done"}
    elif action == "snooze":
        span = _SNOOZE_DEFAULT_DAYS if days is None else days
        if not 1 <= span <= _SNOOZE_MAX_DAYS:
            raise ActionRefused(f"Snooze for 1 to {_SNOOZE_MAX_DAYS} days.")
        fields = {"snoozed_until": utcnow() + timedelta(days=span)}
    elif action == "dismiss":
        fields = {"status": "dismissed"}
        if item.kind == "proposal":
            # Why not, in the owner's words (optional): the manager is shown it,
            # so the same thing is not suggested again.
            reason = rules.clip((answer or "").strip(), 500)
            if reason:
                fields["answer"] = reason
    elif action == "cancel":
        fields = {"status": "cancelled"}
    else:                                # nudge: no change to the card itself
        fields = {}

    updated = await store.update_item(key, fields) if fields else item
    await store.log_event(item.desk_id, "owner", f"owner_{action}", item_id=key)
    if action in ("done", "dismiss") and str(item.source_ref or "").startswith(
            PM_HEALTH_PREFIX):
        # The owner has looked at a manager that failed three times: back to work.
        manager = await store.current_manager(item.desk_id)
        if manager is not None and manager.status == "paused":
            await store.update_manager(manager.id, status="active", failed_streak=0)
            await store.log_event(item.desk_id, "owner", "manager_resumed",
                                  data={"name": manager.name})
    if action == "dismiss" and item.kind == "proposal":
        await store.log_event(item.desk_id, "owner", "proposal_dismissed", item_id=key,
                              data={"title": item.title, "note": fields.get("answer")})
    if action == "cancel" and item.kind == "request":
        # Its work orders stop with it, and so do their live jobs.
        for order in await store.list_orders(item_id=key, open_only=True):
            await cancel_order(order, reason="the owner cancelled the request", actor="owner")
        await close_approval_cards(item.desk_id, key)

    # Tell the PM in the chat, where the owner can see what was said for them.
    if action == "answer":
        await _owner_says(item.desk_id, f"Answer to “{item.title}”: {fields['answer']}",
                          item_id=key)
    elif action == "done":
        await _owner_says(item.desk_id, f"Done: {item.title}", item_id=key)
    elif action == "nudge":
        await _owner_says(item.desk_id, f"Nudge: {item.title} — where does this stand?",
                          item_id=key)
    return updated or item
