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
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from src import audit_log
from src.config import settings
from src.desk import rules, store
from src.desk.collector import pick_repo_path
from src.desk.config import DEFAULT_DESK, DeskConfigError, DeskSpec, desk_for_job, load_desks
from src.desk.store import LedgerUnavailable

logger = logging.getLogger(__name__)

RENDER_LIMIT = 24_000            # characters of JSON a tool result may carry
BRIEF_MAX = 4000
PM_ITEM_KINDS = ("request", "workstream", "owner_action")   # proposals: Phase 3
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


class ToolRefused(ValueError):
    """The call cannot be done as asked. The message goes back to the model."""


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    schema: dict[str, Any]
    handler: Callable[[ToolContext, dict[str, Any]], Awaitable[dict[str, Any]]]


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
                       round=round_ if isinstance(round_, int) else None)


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
        "orders_enabled": False,
        "budget": {"week_overhead_usd": round(overhead, 2),
                   "limit_usd": float(settings.desk_weekly_budget_usd)},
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
    if kind == "proposal":
        raise ToolRefused("proposals arrive in a later phase; record work in flight as a "
                          "workstream and things only the owner can do as an owner_action")
    if kind not in PM_ITEM_KINDS:
        raise ToolRefused(f"kind `{kind}` is not one of {', '.join(PM_ITEM_KINDS)}")
    fields = _clean_fields(args)
    fields["source"] = "pm"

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
            raise ToolRefused(
                "that message is a note about a card (the owner clicked Done, Answer or "
                "Nudge on it), not a new request; update that card instead")
        fields.update(body=message.body, source="owner", source_ref=f"message:{message.id}")

    if args.get("parent_id"):
        fields["parent_id"] = (await _own_item(ctx, args["parent_id"])).id

    evidence = rules.clip(str(args.get("evidence") or ""), 1000)
    existing = None
    if fields.get("source_ref"):
        existing = await store.open_item_by_source(ctx.desk_id, fields["source_ref"])
    if existing is not None:
        return await _update_existing(ctx, existing, kind, fields, evidence)

    errors = rules.validate_item(kind, fields)
    if errors:
        raise ToolRefused("; ".join(errors))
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


_EVIDENCE_NEEDED = (
    "closing an owner action needs evidence: pass evidence=<what you checked that shows "
    "the owner no longer has to do this>")


async def update_item(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    _require_pm(ctx)
    item = await _own_item(ctx, args.get("id"))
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
        "unblocks, steps or question, effort and source_ref).",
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
)

_BY_NAME = {spec.name: spec for spec in TOOL_SPECS}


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
        manager = await store.current_manager(ctx.desk_id)
        if manager is not None:
            ctx = ToolContext(desk_id=ctx.desk_id, role=ctx.role, mode=ctx.mode,
                              job_id=ctx.job_id, manager_id=str(manager.id),
                              manager_name=manager.name)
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
