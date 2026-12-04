"""
The project manager's tools — everything a `pm` session can do to the Desk.

A PM is a read-only session (INV-20): it cannot edit a file, push a commit or
restart a service. These tools are its only way to change anything, and all
they change is the desk ledger: cards, chat messages, delivery records and
its own brief.

Scope is fixed by the JOB, never by an argument: the desk comes from
`job.payload["desk"]["desk_id"]`, and every id a tool is handed must belong
to that desk. A refusal is a sentence the model can act on.

SDK-free on purpose: `src/runner/mcp_desk.py` is the thin adapter that
exposes `TOOL_SPECS` as the in-process `desk` MCP server.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Sequence

from src import audit_log
from src.config import settings
from src.desk import actions, orders, rules, store
from src.desk.collector import pick_repo_path
from src.desk.config import DEFAULT_DESK, DeskConfigError, DeskSpec, desk_for_job, load_desks
from src.desk.store import LedgerUnavailable
from src.registry import models as models_registry
from src.registry import skills as skills_registry

logger = logging.getLogger(__name__)

RENDER_LIMIT = 24_000            # characters of JSON a tool result may carry
BRIEF_MAX = 4000
PM_ITEM_KINDS = ("request", "workstream", "owner_action", "proposal")
_COMMITS_MAX_DAYS, _COMMITS_MAX = 45, 100
_JOBS_MAX_DAYS, _JOBS_MAX = 30, 50

# Card fields a PM may write. `answer`, `snoozed_until` are the owner's;
# `check_note` is the tick's; `source` is set here, never by the caller.
_TEXT_FIELDS = ("blocked_reason", "question", "why", "unblocks")
_LIST_FIELDS = ("acceptance", "plan", "steps")


@dataclass(frozen=True)
class ToolContext:
    desk_id: str
    role: str
    mode: str
    job_id: str
    manager_id: str | None = None
    manager_name: str = ""
    # Set for a work order's worker and evaluator jobs (phase 2):
    item_id: str | None = None
    order_id: str | None = None
    round: int | None = None
    triggers: tuple = ()          # why this wake happened (review mode): [{"item_id", "why"}]


class ToolRefused(ValueError):
    """The call cannot be done as asked. The message goes back to the model."""


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    schema: dict[str, Any]
    handler: Callable[[ToolContext, dict[str, Any]], Awaitable[dict[str, Any]]]
    roles: tuple[str, ...] = ("pm",)       # which desk roles are given this tool


# ── Context ─────────────────────────────────────────────────────────────────


def context_from_job(job: Any) -> ToolContext | None:
    """The desk scope a job carries, or None when it is not a Desk job. Pure.

    A job is a Desk job only when the Desk itself created it
    (`rules.is_desk_job`: `created_by == "desk"` AND a `desk` payload). The
    payload alone is not enough — any session with the dispatch tool can
    enqueue `kind="pm"` with whatever payload it likes."""
    payload = getattr(job, "payload", None)
    if not rules.is_desk_job(payload, getattr(job, "created_by", None)):
        return None
    desk = payload["desk"]
    desk_id, role = desk.get("desk_id"), desk.get("role")
    if not isinstance(desk_id, str) or not desk_id or not isinstance(role, str) or not role:
        return None
    round_ = desk.get("round")
    return ToolContext(desk_id=desk_id, role=role, mode=str(desk.get("mode") or ""),
                       job_id=str(job.id),
                       item_id=str(desk["item_id"]) if desk.get("item_id") else None,
                       order_id=str(desk["order_id"]) if desk.get("order_id") else None,
                       round=round_ if isinstance(round_, int) else None,
                       triggers=tuple(t for t in (desk.get("triggers") or [])
                                      if isinstance(t, dict)))


def _require_pm(ctx: ToolContext) -> None:
    if ctx.role != "pm":
        raise ToolRefused("these tools are for project managers only")


def _desk(ctx: ToolContext) -> DeskSpec:
    try:
        return load_desks()[ctx.desk_id]
    except KeyError:
        raise ToolRefused(f"there is no desk called `{ctx.desk_id}` in desk.yml") from None
    except DeskConfigError as exc:
        raise ToolRefused(f"desk.yml cannot be read: {exc}") from exc


def _id(value: Any, what: str = "id") -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        raise ToolRefused(f"not a valid {what}: {str(value)[:60]!r}") from None


async def _own_item(ctx: ToolContext, value: Any) -> Any:
    item = await store.get_item(_id(value))
    if item is None:
        raise ToolRefused("there is no card with that id")
    if item.desk_id != ctx.desk_id:
        raise ToolRefused("that item belongs to another desk")
    return item


async def _log(ctx: ToolContext, event: str, *, item_id: Any = None,
               data: dict | None = None) -> None:
    await store.log_event(ctx.desk_id, f"pm:{ctx.manager_name or 'unknown'}", event,
                          item_id=item_id, job_id=_job_uuid(ctx), data=data)


def _job_uuid(ctx: ToolContext) -> uuid.UUID | None:
    try:
        return uuid.UUID(ctx.job_id)
    except ValueError:
        return None


# ── Shaping ─────────────────────────────────────────────────────────────────


def _path_or_none(path: Any) -> str | None:
    return str(path) if path is not None else None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _card_line(item: Any, now: datetime) -> dict[str, Any]:
    line = {
        "id": str(item.id), "kind": item.kind, "title": item.title, "status": item.status,
        "as_of": rules.humanize_age(item.as_of, now) + " ago",
        "source_ref": item.source_ref,
    }
    if item.blocked_on:
        line["blocked_on"] = item.blocked_on
    if item.check_note:
        line["check_note"] = item.check_note
    return line


def _card_full(item: Any, now: datetime) -> dict[str, Any]:
    return {
        "id": str(item.id), "kind": item.kind, "title": item.title, "status": item.status,
        "body": item.body, "blocked_on": item.blocked_on, "blocked_reason": item.blocked_reason,
        "acceptance": item.acceptance, "plan": item.plan, "steps": item.steps,
        "question": item.question, "answer": item.answer, "why": item.why,
        "unblocks": item.unblocks, "effort": item.effort, "severity": item.severity,
        "source": item.source, "source_ref": item.source_ref, "check_note": item.check_note,
        "as_of": _iso(item.as_of), "created_at": _iso(item.created_at),
        "updated_at": _iso(item.updated_at),
        "snoozed": rules.is_snoozed(item, now),
    }


def render(result: dict[str, Any], limit: int = RENDER_LIMIT) -> str:
    """Compact JSON for the model, never longer than `limit`. When it would
    be, the longest top-level list is cut back and `<key>_omitted` says by how
    many — a PM must know its view is partial."""
    def default(value: Any) -> str:
        return value.isoformat() if isinstance(value, datetime) else str(value)

    def dump(obj: Any) -> str:
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=default)

    data = dict(result)
    text = dump(data)
    while len(text) > limit:
        lists = {k: v for k, v in data.items() if isinstance(v, list) and len(v) > 1}
        if not lists:
            return text[: limit - 1] + "…"
        key = max(lists, key=lambda k: len(dump(lists[k])))
        kept = len(lists[key]) // 2
        data[f"{key}_omitted"] = data.get(f"{key}_omitted", 0) + len(lists[key]) - kept
        data[key] = lists[key][:kept]
        text = dump(data)
    return text


# ── Reads ───────────────────────────────────────────────────────────────────


async def _suggestions_brief(ctx: ToolContext, items: Sequence[Any],
                             now: datetime) -> dict[str, Any]:
    """What a manager needs to know about its suggestions: the open ones and
    the cap; a yes that has not become a request yet (it must, this session);
    and what the OWNER said no to lately, with their reason — not what the
    manager withdrew itself, which it may raise again when things change."""
    closed = [i for i in await store.list_items(desk_id=ctx.desk_id, kinds=["proposal"],
                                                open_only=False, limit=60)
              if i.status == "approved"]
    waiting: list[dict[str, Any]] = []
    if closed:
        requests = await store.list_items(desk_id=ctx.desk_id, kinds=["request"],
                                          open_only=False, limit=500)
        answered = {r.parent_id for r in requests if r.parent_id is not None}
        lines = {m.item_id: m for m in await store.list_messages(ctx.desk_id, limit=200)
                 if m.author == "owner" and m.item_id is not None}
        for card in closed:
            line = lines.get(card.id)
            if card.id not in answered and line is not None \
                    and line.body == rules.proposal_line(card):
                waiting.append({"id": str(card.id), "title": card.title,
                                "from_message": str(line.id)})
    refused = await store.list_events(ctx.desk_id, "proposal_dismissed",
                                      now - timedelta(days=30), limit=10)
    return {
        "cap": rules.MAX_OPEN_PROPOSALS,
        "open": [{"id": str(i.id), "title": i.title,
                  "age": rules.humanize_age(i.created_at, now)}
                 for i in items if i.kind == "proposal"],
        "approved_waiting": waiting,
        "turned_down": [{"title": (e.data or {}).get("title"),
                         "owner_said": (e.data or {}).get("note"),
                         "age": rules.humanize_age(e.created_at, now)} for e in refused],
    }


async def desk_brief(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    _require_pm(ctx)
    desk = _desk(ctx)
    now = datetime.now(timezone.utc)
    manager = await store.current_manager(ctx.desk_id)
    items = await store.list_items(desk_id=ctx.desk_id, open_only=True, limit=300)
    unanswered = await store.unanswered_owner_messages(ctx.desk_id)
    deliveries = await store.list_deliveries(desk_id=ctx.desk_id, limit=10)
    overhead = await store.desk_overhead_usd(now - timedelta(days=7))
    needs_you = sorted((i for i in items if i.kind == "owner_action"), key=rules.needs_you_key)
    return {
        "you": {
            "name": manager.name if manager else ctx.manager_name,
            "voice": manager.persona if manager else "",
            "generation": manager.generation if manager else 1,
            "desk": desk.label, "mode": ctx.mode,
        },
        "today": now.date().isoformat(),
        "desk": {
            "id": desk.id, "projects": list(desk.projects), "primary": desk.primary,
            "sources": list(desk.sources),
            "repos": [{"name": r.name, "path": _path_or_none(pick_repo_path(r))}
                      for r in desk.repos],
            "last_intake": _iso(manager.last_intake_at) if manager else None,
            "last_standup": _iso(manager.last_standup_at) if manager else None,
        },
        "brief": manager.brief if manager else None,
        "unanswered": [{"id": str(m.id), "body": m.body,
                        "age": rules.humanize_age(m.created_at, now),
                        "about_card": str(m.item_id) if m.item_id else None}
                       for m in unanswered],
        "needs_you": [_card_line(i, now) for i in needs_you],
        "working": [_card_line(i, now) for i in items if rules.board_column(i) == "working"],
        "blocked": [_card_line(i, now) for i in items if rules.board_column(i) == "blocked"],
        "recent_deliveries": [{"id": str(d.id), "what": d.what, "why_source": d.why_source,
                               "delivered_at": _iso(d.delivered_at),
                               "dedupe_key": d.dedupe_key} for d in deliveries],
        "lessons": [],
        "suggestions": await _suggestions_brief(ctx, items, now),
        "orders_enabled": bool(settings.desk_orders_enabled),
        "order_kinds": list(desk.order_kinds),
        "orders": [{"id": str(o.id), "request": str(o.item_id), "title": o.title,
                    "kind": o.kind, "lane": o.lane, "status": o.status, "round": o.round,
                    "age": rules.humanize_age(o.updated_at, now)}
                   for o in await store.list_orders(desk_id=ctx.desk_id, open_only=True)],
        "triggers": [dict(t) for t in ctx.triggers],
        "budget": {"week_overhead_usd": round(overhead, 2),
                   "limit_usd": float(settings.desk_weekly_budget_usd),
                   "worker_jobs_today": await store.worker_jobs_since(
                       ctx.desk_id, now.replace(hour=0, minute=0, second=0, microsecond=0)),
                   "worker_jobs_cap": int(settings.desk_worker_jobs_per_day)},
    }


async def desk_item(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    _require_pm(ctx)
    item = await _own_item(ctx, args.get("id"))
    return {"card": _card_full(item, datetime.now(timezone.utc))}


def _bounded(value: Any, default: int, maximum: int) -> int:
    try:
        number = int(value) if value is not None else default
    except (TypeError, ValueError):
        number = default
    return max(1, min(number, maximum))


async def desk_commits(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    _require_pm(ctx)
    days = _bounded(args.get("since_days"), 14, _COMMITS_MAX_DAYS)
    limit = _bounded(args.get("limit"), 50, _COMMITS_MAX)
    since = datetime.now(timezone.utc) - timedelta(days=days)
    commits = await store.list_commits(ctx.desk_id, since=since, limit=limit)
    return {"since_days": days, "commits": [
        {"sha": c.sha[:10], "repo": c.repo, "author": c.author,
         "committed_at": _iso(c.committed_at), "subject": c.subject,
         "body": rules.clip(c.body, 600),
         "job_id": str(c.job_id) if c.job_id else None} for c in commits]}


async def desk_jobs(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    _require_pm(ctx)
    days = _bounded(args.get("since_days"), 7, _JOBS_MAX_DAYS)
    limit = _bounded(args.get("limit"), 30, _JOBS_MAX)
    desks = load_desks()
    since = datetime.now(timezone.utc) - timedelta(days=days)
    out = []
    for job in await store.recent_jobs(since):
        if job_desk(job, desks) != ctx.desk_id:
            continue
        result = job.result if isinstance(job.result, dict) else {}
        out.append({
            "id": str(job.id), "kind": job.kind, "status": job.status,
            "created_at": _iso(job.created_at), "completed_at": _iso(job.completed_at),
            "cost_usd_list": float(job.cost_usd_list) if job.cost_usd_list is not None else None,
            "summary": rules.clip(result.get("summary"), 300),
            "error": rules.clip(job.error_message, 200),
        })
        if len(out) >= limit:
            break
    return {"since_days": days, "jobs": out}


def job_desk(job: Any, desks: dict[str, DeskSpec]) -> str:
    """Which desk a job belongs to: the desk that launched it, else by project
    slug, else by skill prefix, else `platform` (spec §5.2). Pure."""
    payload = job.payload if isinstance(job.payload, dict) else {}
    desk = payload.get("desk")
    if rules.is_desk_job(payload, getattr(job, "created_by", None)) \
            and desk.get("desk_id") in desks:
        return desk["desk_id"]
    slug = payload.get("project_slug")
    return desk_for_job(job.kind, slug if isinstance(slug, str) else None, desks) or DEFAULT_DESK


# ── Writes ──────────────────────────────────────────────────────────────────


def _clean_fields(args: dict[str, Any]) -> dict[str, Any]:
    """The writable card fields present in `args`, clipped. Unknown keys and
    the keys a PM may not set are dropped silently."""
    fields: dict[str, Any] = {}
    if "title" in args:
        fields["title"] = rules.clip(str(args["title"] or ""), rules.MAX_TITLE)
    if "body" in args:
        fields["body"] = rules.clip(str(args["body"] or ""), rules.MAX_BODY)
    for name in _TEXT_FIELDS:
        if name in args:
            fields[name] = rules.clip(str(args[name] or ""), rules.MAX_BODY)
    for name in ("status", "blocked_on", "severity"):
        if args.get(name) is not None:
            fields[name] = str(args[name]).strip()
    if "effort" in args:
        fields["effort"] = rules.clip(str(args["effort"] or ""), 32)
    if "source_ref" in args:
        if rules.is_reserved_source(args["source_ref"]):
            # `desk:spend:…`, `desk:deploy:…`, `desk:pm-health:…` mark cards
            # the Desk itself raises; two of them carry an Approve button.
            raise ToolRefused("a source_ref beginning `desk:` is reserved for cards the "
                              "Desk itself raises; cite the primary source you verified")
        fields["source_ref"] = rules.clip(str(args["source_ref"] or ""), 255)
    for name in _LIST_FIELDS:
        if name in args and args[name] is not None:
            value = args[name]
            if isinstance(value, list) and all(isinstance(v, str) for v in value):
                # Trimmed, never cut: validate_item refuses an over-long entry.
                value = [v.strip() for v in value if v.strip()]
            fields[name] = value        # a non-list is left for validate_item to refuse
    return fields


async def upsert_item(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    _require_pm(ctx)
    kind = str(args.get("kind") or "")
    if kind not in PM_ITEM_KINDS:
        raise ToolRefused(f"kind `{kind}` is not one of {', '.join(PM_ITEM_KINDS)}")
    fields = _clean_fields(args)
    fields["source"] = "pm"
    suggestion_parent = None

    if kind == "proposal":
        # A suggestion offers work THIS desk would do itself, for the owner's
        # Approve or Dismiss.
        if not settings.desk_orders_enabled or not _desk(ctx).order_kinds:
            raise ToolRefused(
                "this desk cannot order work, so it has nothing to suggest: raise what "
                "only the owner can do as an owner_action")
        if fields.get("status") not in (None, "open"):
            raise ToolRefused(_PROPOSAL_STATUS)

    if kind == "request":
        # A request records something the OWNER asked for, in their words.
        if not args.get("from_message"):
            raise ToolRefused(
                "a request records something the owner asked for: pass "
                "from_message=<the owner message id>. For work you found in the repo use "
                "kind=workstream")
        found = await store.get_messages([_id(args["from_message"], "message id")])
        if not found:
            raise ToolRefused("there is no message with that id")
        message = found[0]
        if message.desk_id != ctx.desk_id:
            raise ToolRefused("that message belongs to another desk")
        if message.author != "owner":
            raise ToolRefused("that is not a message from the owner")
        if message.item_id is not None:
            # A note about a card is not a new request — with ONE exception:
            # the line the owner's Approve on a suggestion stores. That yes is
            # the request, and the suggestion it answers is recorded as its
            # parent.
            about = await store.get_item(message.item_id)
            approved = (about is not None and about.kind == "proposal"
                        and about.status == "approved" and about.desk_id == ctx.desk_id
                        and message.body == rules.proposal_line(about))
            if not approved:
                raise ToolRefused(
                    "that message is a note about a card (the owner clicked Done, Answer "
                    "or Nudge on it), not a new request; update that card instead")
            # One approval, one request — also after that request was closed
            # or cancelled: the owner's yes was for the work once.
            for earlier in await store.list_items(desk_id=ctx.desk_id, kinds=["request"],
                                                  open_only=False, limit=500):
                if earlier.parent_id != about.id:
                    continue
                if not rules.is_open(earlier.status):
                    raise ToolRefused(
                        f"that approval already became a request (“{earlier.title}”, now "
                        f"{earlier.status}) and cannot be used twice; if the work should "
                        f"start again, say so to the owner or raise a new suggestion")
                if earlier.source_ref != f"message:{message.id}":
                    # The same suggestion, answered by another line (a second
                    # approval line can only exist after a fault): still one
                    # request.
                    raise ToolRefused(
                        f"that suggestion already has a request (“{earlier.title}”, id "
                        f"{earlier.id}); update that one instead")
            suggestion_parent = about.id
        fields.update(body=message.body, source="owner", source_ref=f"message:{message.id}")

    if args.get("parent_id"):
        fields["parent_id"] = (await _own_item(ctx, args["parent_id"])).id
    if suggestion_parent is not None:
        fields["parent_id"] = suggestion_parent     # the suggestion it answers, always

    evidence = rules.clip(str(args.get("evidence") or ""), 1000)
    existing = None
    if fields.get("source_ref"):
        existing = await store.open_item_by_source(ctx.desk_id, fields["source_ref"])
    if existing is not None:
        return await _update_existing(ctx, existing, kind, fields, evidence)

    errors = rules.validate_item(kind, fields)
    if errors:
        raise ToolRefused("; ".join(errors))
    if kind == "proposal":
        already = await store.list_items(desk_id=ctx.desk_id, kinds=["proposal"],
                                         open_only=True, limit=50)
        if len(already) >= rules.MAX_OPEN_PROPOSALS:
            raise ToolRefused(
                "three suggestions are already open on this desk, which is the most the "
                "owner is shown at once: wait for an answer, or withdraw one "
                "(update_item status=dismissed with evidence)")
    created_by = f"pm:{ctx.manager_name}"
    if fields.get("source_ref"):
        item, created = await store.upsert_item_by_source(
            ctx.desk_id, kind, fields, created_by=created_by)
    else:
        item, created = await store.create_item(
            ctx.desk_id, kind, fields, created_by=created_by), True
    await _log(ctx, "upsert_item", item_id=item.id,
               data={"kind": kind, "created": created, "title": item.title})
    return {"id": str(item.id), "created": created, "kind": item.kind, "status": item.status}


_KIND_WORDS = {"request": "a request", "workstream": "a workstream",
               "owner_action": "an owner action", "proposal": "a proposal"}
_MERGE_FIELDS = ("title", "status", "blocked_on", "severity", "why", "unblocks", "effort",
                 "steps", "question", "source_ref", "acceptance", "plan")


def _merged(item: Any, fields: dict[str, Any]) -> dict[str, Any]:
    merged = {name: getattr(item, name, None) for name in _MERGE_FIELDS}
    merged.update(fields)
    return merged


def _closing(item: Any, fields: dict[str, Any]) -> bool:
    return "status" in fields and not rules.is_open(fields["status"]) \
        and rules.is_open(item.status)


async def _update_existing(ctx: ToolContext, existing: Any, kind: str,
                           fields: dict[str, Any], evidence: str | None) -> dict[str, Any]:
    """An upsert that lands on an open card with the same `source_ref`. It is
    an UPDATE and obeys every rule `update_item` does: an upsert must not be
    a way around them."""
    if existing.kind != kind:
        raise ToolRefused(
            f"that source_ref is already {_KIND_WORDS[existing.kind]} on your board "
            f"(“{existing.title}”, id {existing.id}) and a card's kind cannot change. "
            f"If this is a different thing give it its own source_ref (for example "
            f"`path#anchor`); to change that card use update_item")
    fields = dict(fields)
    fields.pop("source", None)                  # who raised a card never changes
    if existing.source == "owner":
        fields.pop("body", None)                # the owner's words are not rewritten
    errors = rules.validate_item(kind, _merged(existing, fields))
    if errors:
        raise ToolRefused("; ".join(errors))
    if _closing(existing, fields) and kind == "owner_action" and not evidence:
        raise ToolRefused(_EVIDENCE_NEEDED)
    old_title = existing.title
    if kind == "proposal":
        updated = await store.update_item(existing.id, fields, touch_as_of=True,
                                          expect_status="open")
        if updated is None:
            raise ToolRefused(_PROPOSAL_CLOSED)
    else:
        updated = await store.update_item(existing.id, fields, touch_as_of=True)
    row = updated or existing
    data: dict[str, Any] = {"kind": kind, "created": False, "title": row.title}
    if evidence:
        data["evidence"] = evidence
    await _log(ctx, "upsert_item", item_id=existing.id, data=data)
    out = {"id": str(row.id), "created": False, "kind": row.kind, "status": row.status}
    if fields.get("title") and fields["title"] != old_title:
        out["replaced_title"] = old_title
        out["note"] = (
            "An open card with this source_ref already existed and you have just renamed "
            "it. source_ref must be unique per card: if you meant a DIFFERENT thing, put "
            "the old title back with update_item and create this one with its own "
            "source_ref (for example `path#anchor`).")
    return out


_PROPOSAL_STATUS = (
    "only the owner approves a suggestion; you may reword it while it is open, or "
    "withdraw it (status=dismissed with evidence)")
_PROPOSAL_CLOSED = (
    "that suggestion is closed; raise a new one if something has changed since")


def _check_proposal_change(item: Any, fields: dict[str, Any], evidence: str | None) -> None:
    """What a manager may do to its own suggestion: reword it while open, or
    withdraw it saying why. Approve is the owner's, and a closed one stays
    closed."""
    if item.kind != "proposal":
        return
    if not rules.is_open(item.status):
        raise ToolRefused(_PROPOSAL_CLOSED)
    status = fields.get("status")
    if status == "approved":
        raise ToolRefused(_PROPOSAL_STATUS)
    if status == "dismissed" and not evidence:
        raise ToolRefused("withdrawing a suggestion needs evidence: pass evidence=<why it "
                          "is no longer worth doing>")


_EVIDENCE_NEEDED = (
    "closing an owner action needs evidence: pass evidence=<what you checked that shows "
    "the owner no longer has to do this>")


async def update_item(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    _require_pm(ctx)
    item = await _own_item(ctx, args.get("id"))
    if rules.is_reserved_source(item.source_ref):
        raise ToolRefused("that card was raised by the Desk itself (its source is reserved); "
                          "only the owner acts on it")
    fields = _clean_fields(args)
    verified = bool(args.get("verified"))
    if not fields and not verified:
        raise ToolRefused("nothing to change: pass a field to update, or verified=true")

    if "body" in fields and item.source == "owner":
        raise ToolRefused(
            "that card's body is the owner's words and is not rewritten; put what you "
            "want to add in the title, the plan or the acceptance criteria")
    errors = rules.validate_item(item.kind, _merged(item, fields))
    if errors:
        raise ToolRefused("; ".join(errors))

    evidence = rules.clip(str(args.get("evidence") or ""), 1000)
    if _closing(item, fields) and item.kind == "owner_action" and not evidence:
        raise ToolRefused(_EVIDENCE_NEEDED)
    _check_proposal_change(item, fields, evidence)

    if item.kind == "proposal":
        # Guarded: the owner's Approve or Dismiss may have landed since this
        # session read the card, and a manager's write must not overwrite it.
        updated = await store.update_item(item.id, fields, touch_as_of=verified,
                                          expect_status="open")
        if updated is None:
            raise ToolRefused(_PROPOSAL_CLOSED)
    else:
        updated = await store.update_item(item.id, fields, touch_as_of=verified)
    data: dict[str, Any] = {"changed": sorted(fields), "verified": verified}
    if evidence:
        data["evidence"] = evidence
    await _log(ctx, "update_item", item_id=item.id, data=data)
    row = updated or item
    return {"id": str(row.id), "kind": row.kind, "status": row.status, "title": row.title}


async def post_message(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    _require_pm(ctx)
    body = rules.clip(str(args.get("body") or ""), rules.MAX_BODY)
    if not body:
        raise ToolRefused("the message is empty")
    reply_ids = [_id(v, "message id") for v in (args.get("reply_to") or [])]
    if reply_ids:
        found = await store.get_messages(reply_ids)
        if len(found) != len(set(reply_ids)):
            raise ToolRefused("reply_to names a message that does not exist")
        if any(m.desk_id != ctx.desk_id for m in found):
            raise ToolRefused("reply_to names a message that belongs to another desk")
    item_id = (await _own_item(ctx, args["item_id"])).id if args.get("item_id") else None
    message = await store.add_message(
        ctx.desk_id, "pm", body, manager_id=_id(ctx.manager_id) if ctx.manager_id else None,
        item_id=item_id, job_id=_job_uuid(ctx))
    answered = await store.mark_answered(reply_ids, datetime.now(timezone.utc))
    await _log(ctx, "post_message", item_id=item_id,
               data={"message_id": str(message.id), "answered": answered})
    return {"message_id": str(message.id), "answered": answered}


def _evidence(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    out: dict[str, Any] = {}
    for key in ("commits", "checks"):
        entries = value.get(key)
        if isinstance(entries, list):
            kept = [c for c in (rules.clip(str(e), 200) for e in entries[:rules.MAX_LIST]) if c]
            if kept:
                out[key] = kept
    if isinstance(value.get("url"), str) and value["url"].strip():
        out["url"] = value["url"].strip()[:500]
    return out or None


_DATE_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}")


async def _named_commit_date(ctx: ToolContext, args: dict[str, Any],
                             evidence: dict[str, Any] | None) -> datetime | None:
    """The newest date among the collected commits a delivery names
    (`dedupe_key` and `evidence.commits` together), or None."""
    named = [str(args.get("dedupe_key") or "")] + list((evidence or {}).get("commits") or [])
    dates = [d if d.tzinfo is not None else d.replace(tzinfo=timezone.utc)
             for d in [await store.commit_date(ctx.desk_id, sha)
                       for sha in named[:1 + rules.MAX_LIST]]
             if d is not None]
    return max(dates) if dates else None


async def _delivered_at(ctx: ToolContext, args: dict[str, Any], item: Any,
                        evidence: dict[str, Any] | None) -> datetime:
    """When the thing shipped. In order: the date the manager states; the
    newest date among the collected commits it names; now, but only for an
    OPEN REQUEST being delivered in this session. Anything else is refused —
    a default of "now" stamped a month of history as shipped today
    (2026-12-03), and an `item_id` that names a workstream or a closed card
    must not bring that back.

    A stated date with no time is a DAY, not midnight UTC (which reads as
    the evening before where the owner lives): it becomes the named commit's
    own time when that commit was made within a day of it, else 12:00 UTC."""
    now = datetime.now(timezone.utc)
    raw = str(args.get("delivered_at") or "").strip()
    if raw:
        try:
            stated = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            raise ToolRefused("delivered_at is not a date: use ISO 8601, e.g. "
                              "2026-12-01T10:00:00Z") from None
        if stated.tzinfo is None:
            stated = stated.replace(tzinfo=timezone.utc)
        if _DATE_ONLY.fullmatch(raw):
            commit = await _named_commit_date(ctx, args, evidence)
            near = commit is not None and abs(
                (commit.astimezone(timezone.utc).date() - stated.date()).days) <= 1
            stated = commit if near else stated.replace(hour=12)
        return min(stated, now)
    newest = await _named_commit_date(ctx, args, evidence)
    if newest is not None:
        return min(newest, now)
    if item is not None and item.kind == "request" and rules.is_open(item.status):
        return now
    raise ToolRefused(
        "say when it shipped: pass delivered_at (ISO 8601 — the date of its head commit, "
        "or of the CHANGELOG entry that records it). Without it the Desk would show this "
        "as shipped today.")


async def record_delivery(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    _require_pm(ctx)
    fields: dict[str, Any] = {
        "what": rules.clip(str(args.get("what") or ""), rules.MAX_BODY),
        "why": rules.clip(str(args.get("why") or ""), rules.MAX_BODY),
        "why_source": rules.clip(str(args.get("why_source") or ""), 255),
        "source": str(args.get("source") or "").strip() or None,
    }
    errors = rules.validate_delivery(fields)
    if errors:
        raise ToolRefused("; ".join(errors))
    item = await _own_item(ctx, args["item_id"]) if args.get("item_id") else None
    evidence = _evidence(args.get("evidence"))
    delivered_at = await _delivered_at(ctx, args, item, evidence)
    fields.update(
        item_id=item.id if item else None,
        evidence=evidence,
        lanes=[str(v)[:16] for v in args["lanes"][:4]] if isinstance(args.get("lanes"), list)
        else None,
        live=args.get("live") if isinstance(args.get("live"), bool) else None,
        dedupe_key=rules.clip(str(args.get("dedupe_key") or ""), 96),
        delivered_at=delivered_at,
    )
    delivery, created = await store.add_delivery(ctx.desk_id, fields)
    if created and item is not None and item.kind == "request" and rules.is_open(item.status):
        await store.update_item(item.id, {"status": "delivered"})
    await _log(ctx, "record_delivery", item_id=item.id if item else None,
               data={"delivery_id": str(delivery.id), "created": created})
    return {"id": str(delivery.id), "created": created}


async def set_brief(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    _require_pm(ctx)
    brief = rules.clip(str(args.get("brief") or ""), BRIEF_MAX)
    if not brief:
        raise ToolRefused("the brief is empty")
    if not ctx.manager_id:
        raise ToolRefused("this desk has no manager to keep a brief for")
    await store.update_manager(ctx.manager_id, brief=brief)
    await _log(ctx, "set_brief", data={"chars": len(brief)})
    return {"saved": True, "chars": len(brief)}


# ── Work orders (phase 2) ───────────────────────────────────────────────────

_OPEN_NOTE = ("The Desk starts it within a minute, has a separate evaluator check it, and "
              "wakes you when it passes or fails. Do not wait for it in this session.")
SPEND_SOURCE_PREFIX = rules.SPEND_SOURCE_PREFIX
_MAX_FINDINGS = 12


async def _own_order(ctx: ToolContext, value: Any) -> Any:
    order = await store.get_order(_id(value, "order_id"))
    if order is None:
        raise ToolRefused("there is no work order with that id")
    if order.desk_id != ctx.desk_id:
        raise ToolRefused("that work order belongs to another desk")
    return order


def _order_model(value: Any) -> str | None:
    """A model a manager names for one order: an enabled Anthropic model."""
    if not value:
        return None
    try:
        ref = models_registry.resolve_enabled(str(value).strip())
    except Exception:
        raise ToolRefused(f"model `{value}` is not an enabled model") from None
    if ref.provider != "anthropic":
        raise ToolRefused(f"model `{value}` is another vendor's; a lane is chosen with `lane`, "
                          f"never with `model`")
    return ref.model_id


def _order_evaluator(value: Any) -> str:
    """The evaluator skill of an order: the default, or any skill built for
    the job — tagged `desk-evaluator`, read-only, on an Anthropic model
    (INV-21: other vendors never evaluate)."""
    name = orders.normalize_kind(value) if value else orders.DEFAULT_EVALUATOR
    cfg = skills_registry.load(name)
    if (cfg is None or "desk-evaluator" not in (cfg.tags or [])
            or cfg.privilege_class != "read-only" or cfg.provider != "anthropic"):
        raise ToolRefused(f"evaluator `{name}` is not a read-only skill tagged "
                          f"`desk-evaluator` on an Anthropic model")
    return name


async def _deploy_allowed(ctx: ToolContext, desk: DeskSpec, item: Any) -> None:
    """A deploy may be ORDERED only on a project whose own manifest lets it
    deploy without the owner (`gated-auto`). Anywhere else the question goes
    to the owner as one card per request, the request is parked on them, and
    the order is refused."""
    autonomy = actions.deploy_autonomy(desk)
    if autonomy == "gated-auto":
        return
    target = desk.deploy_target
    if autonomy in (None, "not-deployable"):
        raise ToolRefused("this desk's project is not deployable from the Desk")
    ref = f"{rules.DEPLOY_SOURCE_PREFIX}{item.id}"
    if await store.open_item_by_source(ctx.desk_id, ref) is None:
        rule = ("its manifest could not be read, so the Desk will not deploy it by itself"
                if autonomy == "unknown"
                else f"its manifest says `deploy.autonomy: {autonomy}`")
        await store.create_item(ctx.desk_id, "owner_action", {
            "title": f"Approve deploying {target} for “{rules.clip(item.title, 80)}”",
            "why": (f"The work for this request is pushed, but {target} deploys only with "
                    f"your approval: {rule}."),
            "unblocks": "that request going live",
            "question": f"Deploy {target} now?",
            "effort": "1 min", "severity": "normal", "source": "pm", "source_ref": ref,
            "parent_id": item.id,
        }, created_by=f"pm:{ctx.manager_name or 'unknown'}")
        await store.update_item(item.id, {
            "status": "needs_owner", "blocked_on": "owner",
            "blocked_reason": f"waiting for your approval to deploy {target}"})
        await _log(ctx, "deploy_needs_owner", item_id=item.id,
                   data={"target": target, "autonomy": autonomy})
    raise ToolRefused(f"{target} deploys only on the owner's approval. The question is under "
                      f"Needs you and this request is parked on them: do not order the "
                      f"deploy again; you are woken when they answer.")


async def open_work_order(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    _require_pm(ctx)
    if not settings.desk_orders_enabled:
        raise ToolRefused("work orders are switched off (DESK_ORDERS_ENABLED=0). Record the "
                          "request and its plan; nothing can be built from the Desk right now")
    desk = _desk(ctx)
    item = await _own_item(ctx, args.get("item_id"))
    if item.kind != "request" or not rules.is_open(item.status):
        raise ToolRefused("a work order belongs to an open request on your board: pass the "
                          "request's id as item_id")
    if item.status == "delivered":
        raise ToolRefused("that request is already delivered; the owner reopens it with "
                          "feedback if it is not right")
    if await store.open_item_by_source(ctx.desk_id, f"{SPEND_SOURCE_PREFIX}{item.id}"):
        raise ToolRefused("that request is paused: it passed its spend limit and the owner "
                          "has been asked whether to continue")
    existing = await store.list_orders(item_id=item.id)
    acceptance = args.get("acceptance")
    fields: dict[str, Any] = {
        "kind": orders.normalize_kind(args.get("kind") or orders.DEFAULT_KIND),
        "lane": str(args.get("lane") or "claude").strip(),
        "title": rules.clip(str(args.get("title") or ""), rules.MAX_TITLE) or "",
        "brief": rules.clip(str(args.get("brief") or ""), rules.MAX_BODY) or "",
        "acceptance": ([str(a).strip() for a in acceptance if str(a).strip()]
                       if isinstance(acceptance, list) else acceptance),
        "eval_focus": (str(args["eval_focus"]).strip() or None) if args.get("eval_focus") else None,
        "depends_on": [str(d) for d in (args.get("depends_on") or [])],
    }
    errors = orders.validate_order(
        fields, allowed_kinds=desk.order_kinds,
        sibling_ids={str(o.id) for o in existing},
        # every order but a cancelled one counts: a failed order must not buy a seventh
        open_orders_on_item=sum(1 for o in existing if o.status != "cancelled"),
        per_request_cap=int(settings.desk_orders_per_request))
    if errors:
        raise ToolRefused("; ".join(errors))
    if fields["lane"] != "claude":
        raise ToolRefused("only the claude lane is open so far; the gpt lane arrives with the "
                          "next milestone")
    fields["model"] = _order_model(args.get("model"))
    if fields["kind"] in orders.NO_EVALUATOR_KINDS:
        await _deploy_allowed(ctx, desk, item)        # refuses, or raises the owner action
        fields.update(evaluator=None, acceptance=None, eval_focus=None, model=None)
    else:
        fields["evaluator"] = _order_evaluator(args.get("evaluator"))
    order = await store.create_order(ctx.desk_id, item.id, {**fields, "status": "queued"})
    if item.status != "working":
        await store.update_item(item.id, {"status": "working", "blocked_on": None,
                                          "blocked_reason": None})
    await _log(ctx, "order_opened", item_id=item.id,
               data={"order_id": str(order.id), "kind": order.kind, "lane": order.lane})
    return {"order_id": str(order.id), "sequence": len(existing) + 1, "status": order.status,
            "note": _OPEN_NOTE}


async def cancel_work_order(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    _require_pm(ctx)
    reason = rules.clip(str(args.get("reason") or ""), 500)
    if not reason:
        raise ToolRefused("say why: reason is required")
    order = await _own_order(ctx, args.get("order_id"))
    if order.status not in orders.ORDER_OPEN:
        raise ToolRefused(f"that order is already {order.status}")
    cancelled = await actions.cancel_order(order, reason=reason,
                                           actor=f"pm:{ctx.manager_name or 'unknown'}")
    if cancelled is None:
        raise ToolRefused("that order changed while you were cancelling it; read it again "
                          "with desk_order")
    return {"order_id": str(order.id), "status": "cancelled"}


async def desk_order(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    if ctx.role == "evaluator":
        wanted = args.get("id") or ctx.order_id
        if not ctx.order_id or str(wanted) != str(ctx.order_id):
            raise ToolRefused("an evaluator reads your own order only: call desk_order with "
                              "no id")
    else:
        _require_pm(ctx)
        wanted = args.get("id")
    order = await _own_order(ctx, wanted)
    request = await store.get_item(order.item_id)
    history = list(order.job_ids or [])
    jobs = await store.get_jobs([e.get("job") for e in history])
    now = datetime.now(timezone.utc)
    job_rows = []
    for entry in history:
        job = jobs.get(_id(entry.get("job"), "job id")) if entry.get("job") else None
        job_rows.append({
            "id": str(entry.get("job")), "role": entry.get("role"), "round": entry.get("round"),
            "status": job.status if job else "unknown",
            "terminal_reason": getattr(job, "terminal_reason", None) if job else None,
            "cost_usd_list": float(job.cost_usd_list) if job and job.cost_usd_list else None,
            "summary": rules.clip(str(((job.result or {}) if job else {}).get("summary") or ""),
                                  1500) if job else None,
        })
    worker_ids = [str(e.get("job")) for e in history if e.get("role") == "worker"]
    commits = await store.commits_for_order(order.desk_id, order.id, worker_ids)
    return {
        "id": str(order.id), "title": order.title, "kind": order.kind, "lane": order.lane,
        "status": order.status, "round": order.round, "max_rounds": order.max_rounds,
        "request": ({"id": str(request.id), "title": request.title, "body": request.body}
                    if request else None),
        "brief": order.brief, "acceptance": list(order.acceptance or []),
        "eval_focus": order.eval_focus, "evaluator": order.evaluator, "model": order.model,
        "depends_on": list(order.depends_on or []),
        "commit_trailers": [f"Desk-Order: {order.id}"] + [f"Job: {j}" for j in worker_ids],
        "commits": [{"sha": c.sha[:12], "subject": c.subject,
                     "age": rules.humanize_age(c.committed_at, now)} for c in commits[:20]],
        "jobs": job_rows,
        "evidence": order.evidence or {},
        "verdict": orders.current_verdict(order), "findings": list(order.findings or []),
        "updated": rules.humanize_age(order.updated_at, now),
    }


async def record_verdict(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    if ctx.role != "evaluator" or not ctx.order_id:
        raise ToolRefused("only the evaluator of a work order records a verdict")
    order = await _own_order(ctx, ctx.order_id)
    if not order.eval_job_id or str(order.eval_job_id) != str(ctx.job_id):
        raise ToolRefused("this session is not the current evaluator of that order, so its "
                          "verdict is not taken")
    if order.status != "evaluating":
        raise ToolRefused(f"that order is no longer being evaluated (it is {order.status}); "
                          f"record nothing and say so in your final message")
    if orders.current_verdict(order) is not None:
        raise ToolRefused(f"a verdict for round {order.round} is already recorded "
                          f"({order.verdict}); it stands")
    verdict = str(args.get("verdict") or "").strip().lower()
    if verdict not in orders.VERDICTS:
        raise ToolRefused("verdict must be pass or fail")
    raw_findings = args.get("findings") if isinstance(args.get("findings"), list) else []
    findings = [f for f in (rules.clip(str(x), 1000) for x in raw_findings[:_MAX_FINDINGS]) if f]
    given = args.get("evidence") if isinstance(args.get("evidence"), dict) else {}
    checked = [c for c in (rules.clip(str(x), 600) for x in (given.get("checked") or [])
                           if isinstance(given.get("checked"), list)) if c][:rules.MAX_LIST]
    commits = [str(c)[:40] for c in (given.get("commits") or [])
               if isinstance(given.get("commits"), list)][:rules.MAX_LIST]
    criteria = len(order.acceptance or [])
    if verdict == "fail" and not findings:
        raise ToolRefused("a fail needs at least one finding: what is wrong, where, and what "
                          "done looks like — the next worker sees only these")
    if verdict == "pass" and len(checked) < criteria:
        raise ToolRefused(f"a pass needs every criterion checked: evidence.checked has "
                          f"{len(checked)} entries for {criteria} criteria")
    evidence = {**(order.evidence or {}), "verdict_round": order.round, "checked": checked,
                "commits": commits}
    updated = await store.update_order(
        order.id, {"verdict": verdict, "findings": findings, "evidence": evidence},
        expect_status="evaluating")
    if updated is None:
        raise ToolRefused("that order stopped being evaluated while you were recording; "
                          "nothing was recorded")
    await store.log_event(order.desk_id, "evaluator", "verdict_recorded",
                          item_id=order.item_id, order_id=order.id, job_id=_job_uuid(ctx),
                          data={"order_id": str(order.id), "verdict": verdict,
                                "round": order.round, "findings": len(findings)})
    return {"recorded": verdict, "round": order.round}


# ── Specs ───────────────────────────────────────────────────────────────────

_STR = {"type": "string"}
_STR_LIST = {"type": "array", "items": {"type": "string"}}


def _schema(properties: dict[str, Any], required: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(required)}


_CARD_PROPS: dict[str, Any] = {
    "title": _STR, "body": _STR,
    "status": {"type": "string", "description": "allowed values depend on the card kind"},
    "blocked_on": {"type": "string", "enum": list(rules.BLOCKED_ON)},
    "blocked_reason": _STR,
    "acceptance": {**_STR_LIST, "description": "checkable acceptance criteria (requests)"},
    "plan": {**_STR_LIST, "description": "short ordered plan"},
    "steps": {**_STR_LIST,
              "description": "exact steps for the owner (owner actions); put anything to "
                             "copy — a command, a line to paste — between backticks"},
    "question": {"type": "string", "description": "the exact question for the owner"},
    "why": {"type": "string", "description": "why it matters"},
    "unblocks": {"type": "string", "description": "what it unblocks"},
    "effort": {"type": "string", "description": "e.g. '2 min', '1 h'"},
    "severity": {"type": "string", "enum": list(rules.SEVERITIES)},
    "source_ref": {"type": "string",
                   "description": "the primary source you verified this against "
                                  "(file:line, ledger id, commit sha)"},
}

TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "desk_brief",
        "Call this FIRST. Who you are (name, voice), your desk's projects and primary "
        "documents, your standing brief, the owner's unanswered messages, and every open "
        "card on your board.",
        _schema({}), desk_brief),
    ToolSpec(
        "desk_item", "One card in full, by id.",
        _schema({"id": _STR}, ("id",)), desk_item),
    ToolSpec(
        "desk_commits",
        "Recent commits in your desk's repos, newest first (the collector reads them every "
        "10 minutes; your clone may be older).",
        _schema({"since_days": {"type": "integer", "description": "default 14, max 45"},
                 "limit": {"type": "integer", "description": "default 50, max 100"}}),
        desk_commits),
    ToolSpec(
        "desk_jobs", "Recent server jobs that belong to your desk, with status and summary.",
        _schema({"since_days": {"type": "integer", "description": "default 7, max 30"},
                 "limit": {"type": "integer", "description": "default 30, max 50"}}),
        desk_jobs),
    ToolSpec(
        "post_message",
        "Say something to the owner in your desk's chat. Pass reply_to with the ids of the "
        "owner messages this answers — that is what marks them answered.",
        _schema({"body": _STR, "reply_to": _STR_LIST,
                 "item_id": {"type": "string", "description": "a card this is about"}},
                ("body",)), post_message),
    ToolSpec(
        "upsert_item",
        "Create a card, or update the open card with the same source_ref (source_ref must "
        "be unique per card — use `path#anchor` when one file holds several). kind: "
        "request (needs from_message — the owner's message it records), workstream (work "
        "in flight you found), owner_action (only the owner can do it: needs why, "
        "unblocks, steps or question, effort and source_ref), proposal (a SUGGESTION: "
        "work this desk would do itself if the owner approves — needs why, plan and "
        "effort; no steps, no question; at most three open).",
        _schema({"kind": {"type": "string", "enum": list(PM_ITEM_KINDS)},
                 "evidence": {"type": "string",
                              "description": "what you checked (required when this "
                                             "closes an owner action)"},
                 "from_message": {"type": "string",
                                  "description": "owner message id (requests only)"},
                 "parent_id": {"type": "string",
                               "description": "the request this owner action unblocks"},
                 **_CARD_PROPS}, ("kind", "title")), upsert_item),
    ToolSpec(
        "update_item",
        "Change a card on your board. verified=true records that you just re-checked it "
        "against its source. Closing an owner action needs evidence.",
        _schema({"id": _STR, "verified": {"type": "boolean"},
                 "evidence": {"type": "string",
                              "description": "what you checked (required to close an "
                                             "owner action)"},
                 **_CARD_PROPS}, ("id",)), update_item),
    ToolSpec(
        "record_delivery",
        "Record something that shipped: what it is and why it matters. why_source says "
        "where you read the why (CHANGELOG entry, commit, the owner's message) — or pass "
        "'not recorded' for both rather than inventing one.",
        _schema({"what": _STR, "why": _STR, "why_source": _STR,
                 "source": {"type": "string", "enum": list(rules.DELIVERY_SOURCES)},
                 "item_id": {"type": "string", "description": "the request this delivers"},
                 "delivered_at": {"type": "string",
                                  "description": "ISO 8601: when it SHIPPED (its head "
                                                 "commit's date), never today for history. "
                                                 "May be left out only when dedupe_key is a "
                                                 "commit the Desk has collected, or when "
                                                 "item_id is the open request this "
                                                 "delivers"},
                 "dedupe_key": {"type": "string",
                                "description": "the head commit sha, so re-reading history "
                                               "does not record it twice"},
                 "evidence": {"type": "object", "properties": {
                     "commits": _STR_LIST, "checks": _STR_LIST, "url": _STR}},
                 "live": {"type": "boolean"}, "lanes": _STR_LIST},
                ("what", "why", "why_source", "source")), record_delivery),
    ToolSpec(
        "set_brief",
        "Replace your standing brief: ten lines or fewer on what this project is, how it "
        "ships and what to watch. You read it back at the start of every session.",
        _schema({"brief": _STR}, ("brief",)), set_brief),
    ToolSpec(
        "open_work_order",
        "Have one piece of a request built. The ONLY way you start work. A worker builds it "
        "from your brief, a separate evaluator checks it against your acceptance criteria, "
        "and a failed first round is fixed once automatically. The brief must stand alone "
        "(goal, context, constraints): the worker sees it and the owner's request, nothing "
        "else of your session. One order per independently checkable piece; at most six per "
        "request.",
        _schema({"item_id": {"type": "string", "description": "the request this belongs to"},
                 "title": _STR, "brief": _STR,
                 "acceptance": {**_STR_LIST,
                                "description": "what the evaluator checks, one checkable "
                                               "statement each"},
                 "kind": {"type": "string",
                          "description": "the worker skill; default pm-worker. Must be on "
                                         "your desk's list (desk_brief → order_kinds)"},
                 "lane": {"type": "string", "enum": list(orders.LANES)},
                 "eval_focus": {"type": "string", "enum": list(orders.EVAL_FOCUS)},
                 "evaluator": {"type": "string",
                               "description": "a read-only skill tagged desk-evaluator; "
                                              "default pm-evaluate"},
                 "depends_on": {**_STR_LIST,
                                "description": "ids of this request's orders that must pass "
                                               "first"},
                 "model": {"type": "string",
                           "description": "an Anthropic model for the worker, only when the "
                                          "default has already failed this work"}},
                ("item_id", "title", "brief")), open_work_order),
    ToolSpec(
        "cancel_work_order",
        "Stop an order that is queued, running or being evaluated, and its live job. Say why.",
        _schema({"order_id": _STR, "reason": _STR}, ("order_id", "reason")), cancel_work_order),
    ToolSpec(
        "desk_order",
        "One work order in full: the request, brief and criteria, its jobs round by round, "
        "what is on record from the worker, its commits, the verdict and findings. An "
        "evaluator calls it with no id to get its own order.",
        _schema({"id": {"type": "string", "description": "the order id (managers)"}}),
        desk_order, roles=("pm", "evaluator")),
    ToolSpec(
        "record_verdict",
        "Evaluators only, exactly once per round: pass only when every acceptance criterion "
        "is met. evidence.checked has one entry per criterion saying what you looked at and "
        "saw. A fail needs findings written for the next worker: what is wrong, where, what "
        "done looks like.",
        _schema({"verdict": {"type": "string", "enum": list(orders.VERDICTS)},
                 "findings": _STR_LIST,
                 "evidence": {"type": "object", "properties": {
                     "checked": _STR_LIST, "commits": _STR_LIST}}},
                ("verdict",)), record_verdict, roles=("evaluator",)),
)

_BY_NAME = {spec.name: spec for spec in TOOL_SPECS}


def specs_for(role: str | None) -> tuple[ToolSpec, ...]:
    """The tools a desk role is given. A worker gets none: it builds, it does
    not report or order."""
    return tuple(spec for spec in TOOL_SPECS if role in spec.roles)


# ── The one entry point the MCP adapter calls ───────────────────────────────


def _text(text: str, *, error: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {"content": [{"type": "text", "text": text}]}
    if error:
        out["is_error"] = True
    return out


async def call(name: str, job: Any, args: dict[str, Any] | None) -> dict[str, Any]:
    """Run tool `name` for `job`. Always returns an MCP tool result; never
    raises. The desk scope is read from the job, so nothing in `args` can
    widen it."""
    job_id = str(getattr(job, "id", ""))
    spec = _BY_NAME.get(name)
    ctx = context_from_job(job)
    ok = False
    try:
        if spec is None:
            return _text(f"unknown tool `{name}`", error=True)
        if ctx is None:
            return _text("this session is not a Desk job (the Desk did not start it), so "
                         "the desk tools are not available to it", error=True)
        if not settings.desk_enabled:
            # The kill switch stops sessions already running, not only new wakes.
            return _text("The Desk is switched off (DESK_ENABLED=0). Nothing was read or "
                         "changed. Stop here and say so in your final message.", error=True)
        if ctx.role not in spec.roles:
            return _text(f"Refused: `{name}` is not available to a desk {ctx.role}",
                         error=True)
        manager = await store.current_manager(ctx.desk_id)
        if manager is not None:
            ctx = replace(ctx, manager_id=str(manager.id), manager_name=manager.name)
        result = await spec.handler(ctx, dict(args or {}))
        ok = True
        return _text(render(result))
    except ToolRefused as exc:
        return _text(f"Refused: {exc}", error=True)
    except LedgerUnavailable as exc:
        return _text(f"The desk ledger is unavailable: {exc}", error=True)
    except Exception:
        # Never hand a raw exception to the model: it can carry connection
        # strings. The detail is in the runner log.
        logger.exception("desk tool %s failed (job %s)", name, job_id[:8])
        return _text(f"The `{name}` tool failed on the server side; the error is in the "
                     f"runner log. Carry on with what you have and say so in your final "
                     f"message.", error=True)
    finally:
        try:
            audit_log.append(job_id, "desk_tool", tool=name, ok=ok)
        except Exception:
            logger.exception("desk tool audit append failed (non-fatal)")
