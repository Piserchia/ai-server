"""
Pure Project Desk rules. No database, no Redis, no I/O.

Everything that decides what a card may say or what the tick may do lives
here so it can be tested without a ledger: the vocabularies, card and
delivery validation, the wording of the tick's answer to "delivered? if not,
why?", "Needs you" ordering, commit-trailer parsing and the wake guards.

Spec: docs/superpowers/specs/2026-12-02-project-desk-design.md §5.3–§5.5, §5.9.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any

# ── Vocabularies ────────────────────────────────────────────────────────────

# Job kinds whose cost is the project office's own overhead (PM sessions now;
# evaluators join in Phase 2). Worker jobs are requested work, not overhead.
DESK_KINDS: tuple[str, ...] = ("pm",)
# `jobs.created_by` of every job the Desk itself enqueues (desk/actions.py).
# It is what makes a job a desk job: the payload alone proves nothing, because
# any session holding the dispatch tool can write a payload.
DESK_CREATED_BY = "desk"

ITEM_KINDS: tuple[str, ...] = ("request", "workstream", "owner_action", "proposal")
ITEM_STATUSES: dict[str, tuple[str, ...]] = {
    "request": ("open", "planned", "working", "verifying", "delivered", "closed",
                "blocked", "needs_owner", "cancelled"),
    "workstream": ("working", "blocked", "closed", "cancelled"),
    "owner_action": ("open", "done", "dismissed"),
    "proposal": ("open", "approved", "dismissed"),
}
TERMINAL_STATUSES: tuple[str, ...] = ("closed", "cancelled", "done", "dismissed", "approved")
BLOCKED_ON: tuple[str, ...] = (
    "owner", "worker", "evaluation", "capability", "access", "quota", "external")
SEVERITIES: tuple[str, ...] = ("low", "normal", "high")
PM_MODES: tuple[str, ...] = ("intake", "respond", "standup")
MESSAGE_AUTHORS: tuple[str, ...] = ("owner", "pm", "system")
DELIVERY_SOURCES: tuple[str, ...] = ("request", "loop", "session")
WHY_NOT_RECORDED = "not recorded"

MAX_TITLE = 200
MAX_BODY = 8000
MAX_LIST = 20
MAX_LIST_ITEM = 500

QUEUE_BUSY_DEPTH = 8        # spec §5.4 step 5: no system wake at queue depth ≥ 8

_LIST_FIELDS = ("acceptance", "plan", "steps")
_SEVERITY_RANK = {"high": 0, "normal": 1, "low": 2}
_ARTICLE = {"request": "a request", "workstream": "a workstream",
            "owner_action": "an owner action", "proposal": "a proposal"}


def default_status(kind: str) -> str:
    """The status a new card of this kind starts in."""
    return "working" if kind == "workstream" else "open"


def is_open(status: str) -> bool:
    return status not in TERMINAL_STATUSES


def is_desk_job(payload: dict | None, created_by: str | None) -> bool:
    """True for a job the Desk ITSELF launched (PM today; workers and
    evaluators in Phase 2). Such jobs are retried and reported by the Desk, not
    by the runner's escalation chain or the Telegram failure card, and their
    payload names the desk their tools act on.

    Both halves are required. `created_by` is set by the code that inserts the
    row and cannot be chosen through the dispatch tool (which stamps
    `dispatch-mcp`); without that check a dispatched job carrying a `desk`
    payload could pose as a project manager or silence its own failure."""
    if created_by != DESK_CREATED_BY:
        return False
    desk = (payload or {}).get("desk")
    return isinstance(desk, dict) and bool(desk)


# ── Text ────────────────────────────────────────────────────────────────────


def clip(text: str | None, limit: int) -> str | None:
    """Strip; None for empty; cut to `limit` characters ending in an ellipsis."""
    if text is None:
        return None
    text = str(text).strip()
    if not text:
        return None
    if len(text) <= limit:
        return text
    return text[: max(limit - 1, 0)] + "…"


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def humanize_age(then: datetime, now: datetime) -> str:
    """'40 s', '12 min', '3 h', '2 d', '8 wk'. Never negative."""
    seconds = max(0, int((_aware(now) - _aware(then)).total_seconds()))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min"
    if seconds < 48 * 3600:
        return f"{seconds // 3600} h"
    if seconds < 14 * 86400:
        return f"{seconds // 86400} d"
    return f"{seconds // (7 * 86400)} wk"


# ── Validation ──────────────────────────────────────────────────────────────


def validate_status(kind: str, status: str) -> str | None:
    allowed = ITEM_STATUSES.get(kind)
    if allowed is None:
        return f"kind `{kind}` is not one of {', '.join(ITEM_KINDS)}"
    if status not in allowed:
        return (f"status `{status}` is not allowed for {_ARTICLE[kind]} "
                f"(allowed: {', '.join(allowed)})")
    return None


def validate_item(kind: str, fields: dict[str, Any]) -> list[str]:
    """Why these fields cannot be a card of this kind. Empty list = valid.
    Each entry is a sentence a PM (or a person) can act on."""
    if kind not in ITEM_KINDS:
        return [f"kind `{kind}` is not one of {', '.join(ITEM_KINDS)}"]
    errors: list[str] = []
    if not str(fields.get("title") or "").strip():
        errors.append("title is required")
    status = fields.get("status")
    if status is not None:
        problem = validate_status(kind, str(status))
        if problem:
            errors.append(problem)
    severity = fields.get("severity")
    if severity is not None and severity not in SEVERITIES:
        errors.append(f"severity `{severity}` is not one of {', '.join(SEVERITIES)}")
    blocked_on = fields.get("blocked_on")
    if blocked_on is not None and blocked_on not in BLOCKED_ON:
        errors.append(f"blocked_on `{blocked_on}` is not one of {', '.join(BLOCKED_ON)}")
    if status == "blocked" and not blocked_on:
        errors.append("a blocked card must say what it is blocked on "
                      f"(blocked_on: {', '.join(BLOCKED_ON)})")
    for name in _LIST_FIELDS:
        value = fields.get(name)
        if value is None:
            continue
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            errors.append(f"{name} must be a list of short strings")
        elif len(value) > MAX_LIST:
            errors.append(f"{name} has {len(value)} entries; the limit is {MAX_LIST}")
        else:
            # Refused, never cut: a step can be a command the owner copies.
            for position, entry in enumerate(value, start=1):
                if len(entry) > MAX_LIST_ITEM:
                    errors.append(
                        f"{name} entry {position} is {len(entry)} characters; the limit "
                        f"is {MAX_LIST_ITEM} — shorten it or split it in two")
    if kind == "owner_action":
        # Spec §5.9: an owner action must carry why it matters, what it
        # unblocks, the exact steps or the exact question, an effort estimate
        # and a source. All five, or it is not raised.
        if not str(fields.get("why") or "").strip():
            errors.append("an owner action must say why it matters (why)")
        if not str(fields.get("unblocks") or "").strip():
            errors.append("an owner action must say what it unblocks (unblocks)")
        has_steps = isinstance(fields.get("steps"), list) and any(
            isinstance(s, str) and s.strip() for s in fields["steps"])
        if not has_steps and not str(fields.get("question") or "").strip():
            errors.append("an owner action needs exact steps (steps) or an exact "
                          "question (question)")
        if not str(fields.get("effort") or "").strip():
            errors.append("an owner action needs an effort estimate (effort), e.g. `5 min`")
        if not str(fields.get("source_ref") or "").strip():
            errors.append("an owner action must cite its source (source_ref)")
    return errors


def validate_delivery(fields: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not str(fields.get("what") or "").strip():
        errors.append("what is required")
    if not str(fields.get("why") or "").strip():
        errors.append("why is required")
    if not str(fields.get("why_source") or "").strip():
        errors.append("why_source is required — where the why was read, or the words "
                      f"`{WHY_NOT_RECORDED}`")
    source = fields.get("source")
    if not source:
        errors.append(f"source is required: one of {', '.join(DELIVERY_SOURCES)}")
    elif source not in DELIVERY_SOURCES:
        errors.append(f"source `{source}` is not one of {', '.join(DELIVERY_SOURCES)}")
    return errors


# ── Board ───────────────────────────────────────────────────────────────────


def needs_you_key(item: Any) -> tuple:
    """Sort key for the Needs-you inbox: high severity first, then oldest."""
    return (_SEVERITY_RANK.get(getattr(item, "severity", "normal"), 1),
            _aware(item.created_at))


def is_snoozed(item: Any, now: datetime) -> bool:
    until = getattr(item, "snoozed_until", None)
    return until is not None and _aware(until) > _aware(now)


def board_column(item: Any) -> str | None:
    """Which column of a project board a card sits in, or None when it is not
    a board card (owner actions live under Needs you; delivered work is a
    delivery card; closed work is history)."""
    if item.kind not in ("request", "workstream"):
        return None
    if item.status in ("blocked", "needs_owner"):
        return "blocked"
    if item.status in ("open", "planned", "working", "verifying"):
        return "working"
    return None


def check_note(item: Any, *, now: datetime, orders_enabled: bool, pm_active: bool) -> str:
    """The tick's answer, in words, to "did I deliver this request? If not,
    why not?" (spec G4). Deterministic: costs no model call."""
    status = item.status
    if status in ("delivered", "closed"):
        return "Delivered"
    if status == "cancelled":
        return "Cancelled"
    if status == "needs_owner":
        return f"Not delivered: waiting on you — {item.blocked_reason or 'see Needs you'}"
    if status == "blocked":
        return (f"Not delivered: blocked on {item.blocked_on or 'something unrecorded'} — "
                f"{item.blocked_reason or 'no reason recorded'}")
    # Age is always "since you asked": the one clock a manager touching the
    # card (which stamps updated_at) cannot reset.
    asked = f"asked {humanize_age(item.created_at, now)} ago"
    if status == "open":
        if not pm_active:
            return "Not delivered: no manager is active on this desk"
        return f"Not delivered: {asked}, not planned yet"
    if status == "planned" and not orders_enabled:
        return (f"Not delivered: {asked}, planned; building from the Desk is not "
                f"switched on yet")
    words = {"planned": "planned", "working": "working", "verifying": "being checked"}
    return f"Not delivered: {asked}, {words.get(status, status)}"


# ── Commits ─────────────────────────────────────────────────────────────────

_TRAILER_RE = re.compile(r"^(job|desk-order):[ \t]*(\S+)[ \t]*$", re.IGNORECASE | re.MULTILINE)


def parse_trailers(body: str | None) -> dict[str, str]:
    """`Job: <uuid>` / `Desk-Order: <uuid>` trailer lines of a commit body, as
    {"job": …, "desk-order": …} with canonical lower-case UUIDs. A value that
    is not a UUID is dropped: a trailer is a link, not free text."""
    found: dict[str, str] = {}
    for match in _TRAILER_RE.finditer(body or ""):
        try:
            value = str(uuid.UUID(match.group(2)))
        except ValueError:
            continue
        found[match.group(1).lower()] = value
    return found


# ── Wake guards (spec §5.4 step 5) ──────────────────────────────────────────


def week_overhead_ok(spent_usd: float, budget_usd: float) -> bool:
    """True while the trailing-7-day list-equivalent cost of desk sessions is
    under the weekly budget."""
    return float(spent_usd) < float(budget_usd)


def may_system_wake(*, wakes_today: int, cap: int, paused: bool, queue_depth: int,
                    overhead_ok: bool) -> tuple[bool, str]:
    """May the tick wake a PM on its own? (allowed, reason-when-not). Owner
    messages are not subject to this."""
    if paused:
        return False, "claude window paused"
    if queue_depth >= QUEUE_BUSY_DEPTH:
        return False, "queue is busy"
    if wakes_today >= cap:
        return False, "daily wake cap reached"
    if not overhead_ok:
        return False, "weekly desk budget used"
    return True, ""
