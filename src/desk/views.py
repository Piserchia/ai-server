"""
Shape ledger rows into the JSON the Desk app reads. Pure: rows and `now` in,
plain dicts out — no database, no clock.

The app renders these as text and never as markup, so nothing here escapes
or formats for HTML. Money is always `cost_usd_list` / `week_usd`: a
list-equivalent estimate of subscription usage, never a bill.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping

from src.desk import orders, rules
from src.desk.config import DeskSpec

SUMMARY_MAX = 200


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _age(value: datetime | None, now: datetime) -> str | None:
    return rules.humanize_age(value, now) if value is not None else None


def _id(value: Any) -> str | None:
    return str(value) if value is not None else None


def _money(value: Any) -> float | None:
    return round(float(value), 2) if value is not None else None


# ── Rows ────────────────────────────────────────────────────────────────────


def card(item: Any, now: datetime) -> dict[str, Any]:
    return {
        "id": str(item.id), "desk_id": item.desk_id, "kind": item.kind,
        "title": item.title, "body": item.body, "status": item.status,
        "open": rules.is_open(item.status), "column": rules.board_column(item),
        "blocked_on": item.blocked_on, "blocked_reason": item.blocked_reason,
        "severity": item.severity, "effort": item.effort, "why": item.why,
        "unblocks": item.unblocks, "steps": item.steps, "question": item.question,
        "answer": item.answer, "acceptance": item.acceptance, "plan": item.plan,
        "source": item.source, "source_ref": item.source_ref,
        "parent_id": _id(item.parent_id), "check_note": item.check_note,
        "as_of": _iso(item.as_of), "as_of_age": _age(item.as_of, now),
        "created_at": _iso(item.created_at), "age": _age(item.created_at, now),
        "snoozed": rules.is_snoozed(item, now), "snoozed_until": _iso(item.snoozed_until),
        "approvable": _approvable(item),
    }


def _approvable(item: Any) -> str | None:
    """`spend` or `deploy` when this open card is a question only the owner's
    Approve answers; None for every other card."""
    if item.kind != "owner_action" or not rules.is_open(item.status):
        return None
    ref = str(item.source_ref or "")
    if ref.startswith(rules.SPEND_SOURCE_PREFIX):
        return "spend"
    if ref.startswith(rules.DEPLOY_SOURCE_PREFIX):
        return "deploy"
    return None


def order_out(order: Any, jobs: Mapping[Any, Any], commits: Iterable[Any], now: datetime, *,
              sequence: int) -> dict[str, Any]:
    """One work order for the card drawer: where it stands, round by round."""
    evidence = order.evidence or {}
    rows = []
    for entry in order.job_ids or []:
        job = jobs.get(_as_uuid(entry.get("job")))
        rows.append({
            "id": str(entry.get("job")), "role": entry.get("role"), "round": entry.get("round"),
            "status": job.status if job is not None else "unknown",
            "cost_usd_list": _money(getattr(job, "cost_usd_list", None)),
            "age": _age(getattr(job, "created_at", None), now),
        })
    return {
        "id": str(order.id), "sequence": sequence, "title": order.title, "kind": order.kind,
        "lane": order.lane, "status": order.status, "round": order.round,
        "max_rounds": order.max_rounds,
        "verdict": orders.current_verdict(order),
        "last_findings": list(order.findings or []),
        "held": evidence.get("held"), "failed_reason": evidence.get("failed_reason"),
        "tests": list(evidence.get("tests") or []),
        "cost_usd_list": _money(order.cost_usd_list),
        "updated_age": _age(order.updated_at, now),
        "depends_on": [str(d) for d in (order.depends_on or [])],
        "jobs": rows,
        "commits": [{"sha": c.sha[:10], "subject": c.subject,
                     "age": _age(c.committed_at, now)} for c in commits],
    }


def _as_uuid(value: Any) -> Any:
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        return None


def delivery_card(delivery: Any, now: datetime) -> dict[str, Any]:
    return {
        "id": str(delivery.id), "desk_id": delivery.desk_id,
        "item_id": _id(delivery.item_id), "what": delivery.what, "why": delivery.why,
        "why_source": delivery.why_source, "evidence": delivery.evidence,
        "lanes": delivery.lanes, "source": delivery.source, "live": delivery.live,
        "cost_usd_list": _money(delivery.cost_usd_list), "feedback": delivery.feedback,
        "feedback_note": getattr(delivery, "feedback_note", None),
        "delivered_at": _iso(delivery.delivered_at), "age": _age(delivery.delivered_at, now),
    }


def message_out(message: Any) -> dict[str, Any]:
    return {
        "id": str(message.id), "author": message.author, "body": message.body,
        "item_id": _id(message.item_id), "job_id": _id(message.job_id),
        "created_at": _iso(message.created_at),
        "answered": message.answered_at is not None,
    }


def manager_out(manager: Any, now: datetime) -> dict[str, Any] | None:
    if manager is None:
        return None
    looks = [t for t in (manager.last_intake_at, manager.last_standup_at) if t is not None]
    looked = max(looks) if looks else None
    return {
        "desk_id": manager.desk_id, "name": manager.name, "voice": manager.persona,
        "generation": manager.generation, "status": manager.status,
        "briefed": manager.last_intake_at is not None,
        "last_looked_at": _iso(looked), "last_looked_age": _age(looked, now),
        "failed_streak": int(manager.failed_streak or 0),
    }


def commit_out(commit: Any, now: datetime) -> dict[str, Any]:
    return {
        "sha": commit.sha[:10], "repo": commit.repo, "author": commit.author,
        "subject": commit.subject, "committed_at": _iso(commit.committed_at),
        "age": _age(commit.committed_at, now), "job_id": _id(commit.job_id),
    }


def job_out(job: Any, now: datetime | None = None) -> dict[str, Any]:
    result = job.result if isinstance(job.result, dict) else {}
    desk = (job.payload or {}).get("desk") if isinstance(job.payload, dict) else None
    provider, model = job.resolved_provider, job.resolved_model
    lane = f"{provider}/{model}" if provider and model else (model or provider or None)
    return {
        "id": str(job.id), "kind": job.kind, "status": job.status,
        "created_at": _iso(job.created_at), "completed_at": _iso(job.completed_at),
        "age": _age(job.created_at, now) if now is not None else None,
        "cost_usd_list": _money(job.cost_usd_list), "lane": lane,
        "summary": rules.clip(result.get("summary"), SUMMARY_MAX),
        "error": rules.clip(job.error_message, SUMMARY_MAX),
        "desk_mode": desk.get("mode") if isinstance(desk, dict) else None,
    }


# ── Screens ─────────────────────────────────────────────────────────────────


def build_fleet(*, paused: bool, paused_until: datetime | None, queue_depth: int,
                providers_enabled: Iterable[str], gpt_paused: bool, overhead_usd: float,
                budget_usd: float, desk_enabled: bool,
                work_week_usd: float = 0.0) -> dict[str, Any]:
    """The strip across the top: can work run, how much of the office's own
    weekly budget is used, and what the work the owner asked for has cost."""
    enabled = set(providers_enabled)
    gpt = "off" if "codex" not in enabled else ("paused" if gpt_paused else "on")
    return {
        "claude": {"state": "paused" if paused else "ok",
                   "paused_until": _iso(paused_until) if paused else None,
                   "queue": int(queue_depth)},
        "gpt": {"state": gpt},
        "grok": {"state": "on" if "grok" in enabled else "off"},
        "overhead": {"week_usd": round(float(overhead_usd), 2),
                     "budget_usd": float(budget_usd)},
        "work": {"week_usd": round(float(work_week_usd), 2)},
        "desk_enabled": bool(desk_enabled),
    }


def _needs_you(items: Iterable[Any], now: datetime) -> list[Any]:
    live = [i for i in items if i.kind == "owner_action" and rules.is_open(i.status)
            and not rules.is_snoozed(i, now)]
    return sorted(live, key=rules.needs_you_key)


def suggestion_card(item: Any, now: datetime, *, desk: DeskSpec | None,
                    manager: Any) -> dict[str, Any]:
    """A suggestion (card kind `proposal`) as the app shows it: what the
    manager would do, why, how, and how big — with Approve and Dismiss."""
    return {
        "id": str(item.id), "desk_id": item.desk_id,
        "desk_label": desk.label if desk is not None else item.desk_id,
        "manager": getattr(manager, "name", None),
        "title": item.title, "why": item.why, "plan": list(item.plan or []),
        "effort": item.effort, "unblocks": item.unblocks,
        "age": _age(item.created_at, now),
    }


def _open_suggestions(items: Iterable[Any]) -> list[Any]:
    live = [i for i in items if i.kind == "proposal" and rules.is_open(i.status)]
    return sorted(live, key=lambda i: i.created_at, reverse=True)


def build_home(*, desks: Mapping[str, DeskSpec], managers: Iterable[Any],
               needs_you: Iterable[Any], counts: Mapping[str, Mapping[str, Any]],
               fleet: dict[str, Any], now: datetime,
               suggestions: Iterable[Any] = ()) -> dict[str, Any]:
    by_desk = {m.desk_id: m for m in managers}
    suggests = [suggestion_card(i, now, desk=desks.get(i.desk_id),
                                manager=by_desk.get(i.desk_id))
                for i in _open_suggestions(suggestions)]
    cards = []
    for item in _needs_you(needs_you, now):
        desk = desks.get(item.desk_id)
        cards.append({**card(item, now),
                      "desk_label": desk.label if desk is not None else item.desk_id})
    rows = []
    for desk in desks.values():
        count = counts.get(desk.id, {})
        last = count.get("last_shipped_at")
        rows.append({
            "id": desk.id, "label": desk.label, "active": desk.active,
            "pm": manager_out(by_desk.get(desk.id), now),
            "working": int(count.get("working", 0)),
            "blocked": int(count.get("blocked", 0)),
            "shipped_7d": int(count.get("shipped", 0)),
            "last_shipped_at": _iso(last), "last_shipped_age": _age(last, now),
            "needs_you": sum(1 for c in cards if c["desk_id"] == desk.id),
            "suggests": sum(1 for s in suggests if s["desk_id"] == desk.id),
        })
    return {"fleet": fleet, "needs_you": cards, "suggests": suggests, "desks": rows,
            "generated_at": _iso(now)}


def _collector_problems(events: Iterable[Any], now: datetime) -> list[dict[str, Any]]:
    """One line per distinct (repo, problem), its most recent sighting. The
    activity feed claims to be current; when git could not be read it must
    say so instead of looking quietly stale."""
    seen: dict[tuple[Any, str], dict[str, Any]] = {}
    for event in sorted(events, key=lambda e: e.created_at, reverse=True):
        data = event.data if isinstance(event.data, dict) else None
        if not data or not data.get("problem"):
            continue
        key = (data.get("repo"), str(data["problem"]))
        if key not in seen:
            seen[key] = {"repo": data.get("repo"),
                         "problem": rules.clip(str(data["problem"]), SUMMARY_MAX),
                         "age": _age(event.created_at, now)}
    return list(seen.values())


def build_project(*, desk: DeskSpec, manager: Any, items: Iterable[Any],
                  deliveries: Iterable[Any], messages: Iterable[Any],
                  commits: Iterable[Any], jobs: Iterable[Any], problems: Iterable[Any],
                  pm_busy: bool, now: datetime) -> dict[str, Any]:
    items = list(items)
    columns: dict[str, list[dict[str, Any]]] = {"working": [], "blocked": []}
    for item in items:
        column = rules.board_column(item) if rules.is_open(item.status) else None
        if column:
            columns[column].append(card(item, now))
    snoozed = sum(1 for i in items if i.kind == "owner_action" and rules.is_open(i.status)
                  and rules.is_snoozed(i, now))
    return {
        "desk": {"id": desk.id, "label": desk.label, "projects": list(desk.projects)},
        "pm": manager_out(manager, now),
        "pm_busy": bool(pm_busy),
        "needs_you": [card(i, now) for i in _needs_you(items, now)],
        "snoozed_count": snoozed,
        "working": columns["working"],
        "blocked": columns["blocked"],
        "delivered": [delivery_card(d, now) for d in deliveries],
        "suggests": [suggestion_card(i, now, desk=desk, manager=manager)
                     for i in _open_suggestions(items)],
        "messages": [message_out(m) for m in messages],
        "activity": {"commits": [commit_out(c, now) for c in commits],
                     "jobs": [job_out(j, now) for j in jobs],
                     "problems": _collector_problems(problems, now)},
        "generated_at": _iso(now),
    }


def build_item(*, item: Any, desk: DeskSpec | None, waiting_on: Iterable[Any],
               now: datetime, orders: Iterable[dict[str, Any]] = (),
               spend: dict[str, float] | None = None) -> dict[str, Any]:
    """`orders` are `order_out` rows, oldest first; `spend` is what the
    request's workers have cost against its limit, list-equivalent."""
    return {
        "card": card(item, now),
        "desk": {"id": item.desk_id, "label": desk.label if desk else item.desk_id},
        "waiting_on": [card(i, now) for i in waiting_on],
        "orders": list(orders),
        "spend": spend,
    }
