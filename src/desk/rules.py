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
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Sequence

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
    "owner_action": ("open", "done", "dismissed", "approved"),
    "proposal": ("open", "approved", "dismissed"),
}
TERMINAL_STATUSES: tuple[str, ...] = ("closed", "cancelled", "done", "dismissed", "approved")
BLOCKED_ON: tuple[str, ...] = (
    "owner", "worker", "evaluation", "capability", "access", "quota", "external")
SEVERITIES: tuple[str, ...] = ("low", "normal", "high")
PM_MODES: tuple[str, ...] = ("intake", "respond", "standup", "review")
MESSAGE_AUTHORS: tuple[str, ...] = ("owner", "pm", "system")
DELIVERY_SOURCES: tuple[str, ...] = ("request", "loop", "session")
WHY_NOT_RECORDED = "not recorded"

MAX_TITLE = 200
MAX_BODY = 8000
MAX_LIST = 20
# Suggestion cards (kind `proposal`): what a manager offers to do, for the
# owner's Approve or Dismiss. Few, so each is read.
MAX_OPEN_PROPOSALS = 3
APPROVED_PREFIX = "Approved suggestion: "     # the owner chat line an approval stores
# The owner asked a manager to go through its open owner actions and sort
# them: only the owner can do it / a decision / the desk can do it itself.
# A job's own session limit is clamped by the runner
# (`runner.session.resolve_session_timeout`); the same bounds here, so what a
# worker is TOLD it has is what it gets. Pinned equal by a test.
WORKER_SESSION_MIN_S = 60
WORKER_SESSION_MAX_S = 5400


def worker_session_seconds(raw: Any) -> int:
    """`DESK_WORKER_SESSION_S` as the runner will apply it. Pure."""
    try:
        value = int(raw)
    except (TypeError, ValueError, OverflowError):
        value = WORKER_SESSION_MAX_S
    return max(WORKER_SESSION_MIN_S, min(value, WORKER_SESSION_MAX_S))


RESORT_TRIGGER = "resort"
RESORT_NOTE = "re-sort your board"
MAX_LIST_ITEM = 500

SHA_PREFIX = re.compile(r"[0-9a-f]{7,40}")    # what may name one commit

QUEUE_BUSY_DEPTH = 8        # spec §5.4 step 5: no system wake at queue depth ≥ 8

_LIST_FIELDS = ("acceptance", "plan", "steps")
_SEVERITY_RANK = {"high": 0, "normal": 1, "low": 2}
_ARTICLE = {"request": "a request", "workstream": "a workstream",
            "owner_action": "an owner action", "proposal": "a proposal"}


def default_status(kind: str) -> str:
    """The status a new card of this kind starts in."""
    return "working" if kind == "workstream" else "open"


def proposal_line(item: Any) -> str:
    """The owner chat line that approving a suggestion stores: one line,
    whatever the title holds. Pure."""
    title = "".join(ch for ch in str(getattr(item, "title", "") or "")
                    if ch.isspace() or unicodedata.category(ch) not in ("Cf", "Cc", "Co", "Cs"))
    return APPROVED_PREFIX + (clip(" ".join(title.split()), 200) or "")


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


DESK_ROLES: tuple[str, ...] = ("pm", "worker", "evaluator")
OVERHEAD_ROLES: tuple[str, ...] = ("pm", "evaluator")   # what the weekly budget counts


def desk_role(payload: dict | None, created_by: str | None) -> str | None:
    """The role of a job the Desk created (`pm`, `worker`, `evaluator`), or
    None when it is not a desk job. A payload from anywhere else proves
    nothing (see `is_desk_job`)."""
    if not is_desk_job(payload, created_by):
        return None
    role = (payload or {}).get("desk", {}).get("role")
    return role if role in DESK_ROLES else None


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
    if kind == "proposal":
        # A suggestion is work this desk would do itself: what (title), why
        # it matters, how (plan) and how big (effort). It is not a chore for
        # the owner (steps), not a decision (question) and not yet a request
        # (acceptance criteria are written when it is approved).
        if not str(fields.get("why") or "").strip():
            errors.append("a suggestion must say why it matters (why)")
        plan = fields.get("plan")
        if not (isinstance(plan, list) and any(isinstance(p, str) and p.strip() for p in plan)):
            errors.append("a suggestion must say what you would do (plan: a short list)")
        if not str(fields.get("effort") or "").strip():
            errors.append("a suggestion needs a rough size (effort), e.g. `one small order`")
        if fields.get("steps"):
            errors.append("a suggestion has no steps: steps are for something only the owner "
                          "can do, which is an owner_action")
        if str(fields.get("question") or "").strip():
            errors.append("a suggestion has no question: a decision for the owner is an "
                          "owner_action with a question")
        if fields.get("acceptance"):
            errors.append("a suggestion has no acceptance criteria yet: write them on the "
                          "request once the owner approves")
        if fields.get("blocked_on"):
            errors.append("a suggestion is not blocked on anything (blocked_on): it waits "
                          "for the owner's Approve or Dismiss")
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


# ── Urgent "Needs you" alerts (spec §5.9) ───────────────────────────────────

ALERT_EVENT = "needs_you_alert"     # one desk_events row per card told about
ALERT_SEVERITY = "high"
ALERT_MAX_LINES = 6

_SCHEME_LINK = re.compile(r"(?i)[a-z][a-z0-9+.-]{0,31}://\S*")
_ALERT_SIGILS = re.compile(r"[/@#$.]")
_ZWSP = "\u200b"
# Unicode categories with no place in one line of a card: format characters
# (zero-width, bidi overrides, BOM), controls, private use, surrogates.
_ALERT_DROP = frozenset({"Cf", "Cc", "Co", "Cs"})


def needs_alert(item: Any, now: datetime) -> bool:
    """An urgent card the owner is told about outside the Desk: an open,
    high-severity owner action that is not snoozed."""
    return (item.kind == "owner_action" and is_open(item.status)
            and getattr(item, "severity", "normal") == ALERT_SEVERITY
            and not is_snoozed(item, now))


def _alert_plain(text: Any, limit: int) -> str:
    """One line of manager-written text made safe for a chat message.

    Telegram turns addresses, `/commands`, `@names`, `#tags` and `$TICKERS`
    into things a thumb can tap, even with no parse mode, and a tapped
    command is SENT to the bot as the owner. A manager reads untrusted text,
    so nothing it writes may arrive tappable. Three steps, in this order:

    1. whitespace (newlines included) collapses to single spaces, and
       invisible format and control characters are dropped;
    2. an address with a scheme is replaced by a marker (cosmetic: step 3
       would break it anyway);
    3. a zero-width space goes after EVERY `/ @ # $ .` — unconditionally.
       Looking at the neighbouring character is not enough: Telegram deletes
       some characters (U+202A-202E, U+030A, U+0333, U+033F) before it looks
       for entities, so `/<deleted>resume` reaches it as `/resume`. Found by
       review against TDLib's parser, 2026-12-03.

    The only link in an alert is the Desk's own, added by `alert_text`."""
    line = " ".join(str(text or "").split())
    line = "".join(ch for ch in line if unicodedata.category(ch) not in _ALERT_DROP)
    line = _SCHEME_LINK.sub("[link: see the Desk]", line)
    line = _ALERT_SIGILS.sub(lambda m: m.group(0) + _ZWSP, line)
    return clip(line, limit) or ""


def alert_text(cards: Sequence[tuple[str, Any]], *, base_url: str = "") -> str:
    """Pure. The body of the ONE Telegram message for these cards; `cards` is
    (desk label, card) pairs, most urgent first. Plain text, one line per
    field. `base_url` is the dashboard's address; empty → no link."""
    base = (base_url or "").strip().rstrip("/")
    if len(cards) == 1:
        label, item = cards[0]
        lines = [f"{label}: {_alert_plain(item.title, 160)}"]
        why = _alert_plain(getattr(item, "why", None), 300)
        if why:
            lines.append(f"Why: {why}")
        effort = _alert_plain(getattr(item, "effort", None), 80)
        if effort:
            lines.append(f"Effort: {effort}")
        lines.append(f"{base}/desk#/p/{item.desk_id}/i/{item.id}" if base
                     else "Open the Desk: it is under Needs you.")
        return "\n".join(lines)
    lines = [f"{len(cards)} urgent items need you:"]
    lines += [f"- {label}: {_alert_plain(item.title, 120)}"
              for label, item in cards[:ALERT_MAX_LINES]]
    if len(cards) > ALERT_MAX_LINES:
        lines.append(f"and {len(cards) - ALERT_MAX_LINES} more")
    lines.append(f"{base}/desk#/" if base else "Open the Desk: they are under Needs you.")
    return "\n".join(lines)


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


RESERVED_SOURCE_PREFIX = "desk:"          # cards only the Desk itself raises; no manager may write one
SPEND_SOURCE_PREFIX = "desk:spend:"     # an OPEN card with this source_ref = paused for spend
DEPLOY_SOURCE_PREFIX = "desk:deploy:"   # "may this request's work be deployed?" — owner only
DELIVERED_CLOSE_DAYS = 7                 # a delivery with no feedback closes its request


def check_note(item: Any, *, now: datetime, orders_enabled: bool, pm_active: bool,
               order_note: str = "") -> str:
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
    if order_note and status in ("working", "verifying"):
        # Phase 2: where its work orders stand (`orders.order_note`).
        return f"Not delivered: {order_note}"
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


# ── Review wakes and backoff (spec §5.4 steps 4 and 5) ──────────────────────

BACKOFF_S: tuple[int, ...] = (1800, 7200, 28800, 86400)    # 30 min, 2 h, 8 h, 24 h
MAX_UNPRODUCTIVE = 3            # wakes that changed nothing before the owner is asked
NO_ORDERS_AFTER_S = 600         # a recorded request with no order after this is reviewed
STALLED_AFTER_S = 7200          # "working", nothing alive, nothing changed for this long
_NO_REVIEW = ("needs_owner", "blocked", "delivered")


def next_wake_after(unproductive_wakes: int, now: datetime) -> datetime:
    """When a request whose last wake changed nothing may be woken for again."""
    step = min(max(int(unproductive_wakes), 1), len(BACKOFF_S)) - 1
    return now + timedelta(seconds=BACKOFF_S[step])


def superseded(order: Any, orders: Sequence[Any]) -> bool:
    """Pure. A FAILED order the manager has since re-planned around: another
    order of the same request, not cancelled, was opened after this one
    failed. Such a failure has been dealt with; it no longer says anything
    about where the request stands."""
    if order.status != "failed":
        return False
    ended = getattr(order, "finished_at", None) or getattr(order, "updated_at", None)
    if ended is None:
        return False
    ended = _aware(ended)
    for other in orders:
        opened = getattr(other, "created_at", None)
        if str(other.id) != str(order.id) and other.status != "cancelled" \
                and opened is not None and _aware(opened) >= ended:
            return True
    return False


def review_triggers(item: Any, orders: list[Any], *, now: datetime,
                    last_review_at: datetime | None) -> list[str]:
    """Why this request needs its manager to look at it now; empty = it does
    not. Pure. A request that waits on the owner, is blocked, or is already
    delivered never wakes a manager by itself."""
    if item.kind != "request" or not is_open(item.status) or item.status in _NO_REVIEW:
        return []
    live = [o for o in orders if o.status != "cancelled"]
    if item.status == "verifying":
        return ["orders_passed"]
    since = _aware(last_review_at) if last_review_at is not None else None
    for order in live:
        finished = getattr(order, "finished_at", None)
        if order.status == "failed" and not superseded(order, live) \
                and (since is None or finished is None or _aware(finished) > since):
            return ["order_failed"]
    if item.status in ("open", "planned") and not orders:
        age = (_aware(now) - _aware(item.created_at)).total_seconds()
        return ["no_orders"] if age >= NO_ORDERS_AFTER_S else []
    if item.status == "working" and not [o for o in live if o.status in
                                         ("queued", "running", "evaluating")]:
        stamps = [_aware(item.updated_at)] + [_aware(o.updated_at) for o in orders]
        if (_aware(now) - max(stamps)).total_seconds() >= STALLED_AFTER_S:
            return ["stalled"]
    return []


def review_fingerprint(item: Any, orders: list[Any]) -> str:
    """What a review wake could have changed, as one comparable string: the
    request's status, and every order's status and round. Unchanged after
    the manager's session = an unproductive wake.

    The card's last-touched time is deliberately NOT part of it: a manager
    with nothing to change is told to write why in `blocked_reason`, and if
    that counted as progress the three-strikes rule could never be reached."""
    rows = sorted(f"{o.id}:{o.status}:{o.round}" for o in orders)
    return f"{item.status}|{';'.join(rows)}"


def is_reserved_source(source_ref: Any) -> bool:
    return str(source_ref or "").strip().lower().startswith(RESERVED_SOURCE_PREFIX)


def is_approval_source(source_ref: Any) -> bool:
    ref = str(source_ref or "")
    return ref.startswith(SPEND_SOURCE_PREFIX) or ref.startswith(DEPLOY_SOURCE_PREFIX)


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
