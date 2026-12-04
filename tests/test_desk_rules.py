"""Pure Project Desk rules: vocabularies, validation, wording, ordering."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from src.desk import rules

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)


def _item(**over) -> SimpleNamespace:
    base = dict(
        id=uuid.uuid4(), desk_id="atlas", kind="request", title="Ship it", status="open",
        blocked_on=None, blocked_reason=None, severity="normal", snoozed_until=None,
        created_at=NOW - timedelta(hours=2), updated_at=NOW - timedelta(hours=2),
    )
    base.update(over)
    return SimpleNamespace(**base)


# ── vocabularies ────────────────────────────────────────────────────────────

def test_vocabularies_are_the_spec_values():
    assert rules.ITEM_KINDS == ("request", "workstream", "owner_action", "proposal")
    assert rules.ITEM_STATUSES["request"] == (
        "open", "planned", "working", "verifying", "delivered", "closed",
        "blocked", "needs_owner", "cancelled")
    assert rules.BLOCKED_ON == (
        "owner", "worker", "evaluation", "capability", "access", "quota", "external")
    assert rules.TERMINAL_STATUSES == ("closed", "cancelled", "done", "dismissed", "approved")
    assert rules.PM_MODES == ("intake", "respond", "standup", "review")
    assert rules.DESK_KINDS == ("pm",)


def test_default_status_per_kind():
    assert rules.default_status("request") == "open"
    assert rules.default_status("workstream") == "working"
    assert rules.default_status("owner_action") == "open"
    assert rules.default_status("proposal") == "open"


# ── clip ────────────────────────────────────────────────────────────────────

def test_clip():
    assert rules.clip(None, 5) is None
    assert rules.clip("  hi  ", 5) == "hi"
    assert rules.clip("abcdefgh", 5) == "abcd…"
    assert len(rules.clip("x" * 500, 200)) == 200
    assert rules.clip("   ", 5) is None


# ── validate_item ───────────────────────────────────────────────────────────

def test_validate_item_accepts_a_minimal_request():
    assert rules.validate_item("request", {"title": "Add a chart"}) == []


def test_validate_item_requires_a_title():
    assert rules.validate_item("request", {"title": "   "}) == ["title is required"]
    assert rules.validate_item("request", {}) == ["title is required"]


def test_validate_item_rejects_unknown_kind():
    errs = rules.validate_item("epic", {"title": "x"})
    assert errs == ["kind `epic` is not one of request, workstream, owner_action, proposal"]


def test_validate_item_status_must_fit_the_kind():
    errs = rules.validate_item("workstream", {"title": "x", "status": "verifying"})
    assert errs == ["status `verifying` is not allowed for a workstream "
                    "(allowed: working, blocked, closed, cancelled)"]


def test_validate_item_blocked_needs_blocked_on():
    errs = rules.validate_item("request", {"title": "x", "status": "blocked"})
    assert errs == ["a blocked card must say what it is blocked on (blocked_on: "
                    "owner, worker, evaluation, capability, access, quota, external)"]
    assert rules.validate_item(
        "request", {"title": "x", "status": "blocked", "blocked_on": "quota"}) == []
    assert rules.validate_item("request", {"title": "x", "blocked_on": "weather"}) == [
        "blocked_on `weather` is not one of owner, worker, evaluation, capability, "
        "access, quota, external"]


def test_validate_item_severity():
    assert rules.validate_item("request", {"title": "x", "severity": "urgent"}) == [
        "severity `urgent` is not one of low, normal, high"]


def test_validate_item_owner_action_must_be_actionable():
    # Spec §5.9: why it matters, what it unblocks, exact steps or the exact
    # question, an effort estimate and a source — all five, or it is not raised.
    errs = rules.validate_item("owner_action", {"title": "Rotate the keys"})
    assert errs == [
        "an owner action must say why it matters (why)",
        "an owner action must say what it unblocks (unblocks)",
        "an owner action needs exact steps (steps) or an exact question (question)",
        "an owner action needs an effort estimate (effort), e.g. `5 min`",
        "an owner action must cite its source (source_ref)",
    ]
    ok = {"title": "Rotate the keys", "why": "they leaked", "unblocks": "the deploy",
          "steps": ["do it"], "effort": "5 min", "source_ref": ".context/CONTEXT.md:40"}
    assert rules.validate_item("owner_action", ok) == []
    ok_q = {"title": "Close it?", "why": "w", "unblocks": "u", "effort": "1 min",
            "question": "Close B-0008?", "source_ref": "x"}
    assert rules.validate_item("owner_action", ok_q) == []
    for missing in ("unblocks", "effort"):
        assert len(rules.validate_item("owner_action", {**ok, missing: "  "})) == 1


def test_validate_item_refuses_an_over_long_list_entry_instead_of_cutting_it():
    # A step can be a command the owner copies; a silently shortened one is worse
    # than a refusal.
    long = "x" * (rules.MAX_LIST_ITEM + 1)
    assert rules.validate_item("request", {"title": "t", "steps": ["ok", long]}) == [
        f"steps entry 2 is {rules.MAX_LIST_ITEM + 1} characters; the limit is "
        f"{rules.MAX_LIST_ITEM} — shorten it or split it in two"]
    assert rules.validate_item("request", {"title": "t", "plan": ["x" * rules.MAX_LIST_ITEM]}) == []


def test_validate_item_lists_are_bounded_lists_of_strings():
    assert rules.validate_item("request", {"title": "x", "acceptance": "works"}) == [
        "acceptance must be a list of short strings"]
    assert rules.validate_item("request", {"title": "x", "plan": [1, 2]}) == [
        "plan must be a list of short strings"]
    too_many = ["s"] * (rules.MAX_LIST + 1)
    assert rules.validate_item("request", {"title": "x", "steps": too_many}) == [
        f"steps has {rules.MAX_LIST + 1} entries; the limit is {rules.MAX_LIST}"]


def test_validate_status():
    assert rules.validate_status("request", "planned") is None
    assert rules.validate_status("owner_action", "working") == (
        "status `working` is not allowed for an owner action "
        "(allowed: open, done, dismissed, approved)")


def test_is_open():
    assert rules.is_open("working") and rules.is_open("needs_owner")
    assert not rules.is_open("done") and not rules.is_open("approved")


# ── validate_delivery ───────────────────────────────────────────────────────

def test_validate_delivery_requires_what_why_and_a_source_for_the_why():
    assert rules.validate_delivery({}) == [
        "what is required", "why is required",
        "why_source is required — where the why was read, or the words `not recorded`",
        "source is required: one of request, loop, session",
    ]
    ok = {"what": "Chart added", "why": "not recorded", "why_source": "not recorded",
          "source": "session"}
    assert rules.validate_delivery(ok) == []
    assert rules.validate_delivery({**ok, "source": "magic"}) == [
        "source `magic` is not one of request, loop, session"]


# ── ordering / board ────────────────────────────────────────────────────────

def test_needs_you_key_orders_high_severity_then_oldest():
    old_normal = _item(severity="normal", created_at=NOW - timedelta(days=9))
    new_high = _item(severity="high", created_at=NOW - timedelta(hours=1))
    old_high = _item(severity="high", created_at=NOW - timedelta(days=2))
    low = _item(severity="low", created_at=NOW - timedelta(days=30))
    ordered = sorted([old_normal, new_high, low, old_high], key=rules.needs_you_key)
    assert ordered == [old_high, new_high, old_normal, low]


def test_is_snoozed():
    assert not rules.is_snoozed(_item(), NOW)
    assert rules.is_snoozed(_item(snoozed_until=NOW + timedelta(days=1)), NOW)
    assert not rules.is_snoozed(_item(snoozed_until=NOW - timedelta(seconds=1)), NOW)


@pytest.mark.parametrize("kind, status, column", [
    ("request", "open", "working"),
    ("request", "planned", "working"),
    ("request", "working", "working"),
    ("request", "verifying", "working"),
    ("request", "blocked", "blocked"),
    ("request", "needs_owner", "blocked"),
    ("request", "delivered", None),
    ("request", "closed", None),
    ("workstream", "working", "working"),
    ("workstream", "blocked", "blocked"),
    ("workstream", "closed", None),
    ("owner_action", "open", None),
    ("proposal", "open", None),
])
def test_board_column(kind, status, column):
    assert rules.board_column(_item(kind=kind, status=status)) == column


# ── check_note: the tick's answer in words ──────────────────────────────────

def _note(item, **kw):
    kw.setdefault("orders_enabled", False)
    kw.setdefault("pm_active", True)
    return rules.check_note(item, now=NOW, **kw)


def test_check_note_delivered_and_cancelled():
    assert _note(_item(status="delivered")) == "Delivered"
    assert _note(_item(status="closed")) == "Delivered"
    assert _note(_item(status="cancelled")) == "Cancelled"


def test_check_note_waiting_on_owner():
    assert _note(_item(status="needs_owner", blocked_reason="rotate the keys")) == (
        "Not delivered: waiting on you — rotate the keys")
    assert _note(_item(status="needs_owner")) == (
        "Not delivered: waiting on you — see Needs you")


def test_check_note_blocked():
    item = _item(status="blocked", blocked_on="quota", blocked_reason="window paused")
    assert _note(item) == "Not delivered: blocked on quota — window paused"
    assert _note(_item(status="blocked", blocked_on="access")) == (
        "Not delivered: blocked on access — no reason recorded")


def test_check_note_open():
    assert _note(_item(status="open")) == "Not delivered: asked 2 h ago, not planned yet"
    assert _note(_item(status="open"), pm_active=False) == (
        "Not delivered: no manager is active on this desk")


def test_check_note_planned_before_orders_exist():
    item = _item(status="planned", created_at=NOW - timedelta(days=9))
    assert _note(item) == (
        "Not delivered: asked 9 d ago, planned; building from the Desk is not switched on yet")
    assert _note(item, orders_enabled=True) == "Not delivered: asked 9 d ago, planned"


def test_check_note_working_and_verifying():
    item = _item(status="working", created_at=NOW - timedelta(days=3))
    assert _note(item, orders_enabled=True) == "Not delivered: asked 3 d ago, working"
    item = _item(status="verifying", created_at=NOW - timedelta(seconds=40))
    assert _note(item, orders_enabled=True) == "Not delivered: asked 40 s ago, being checked"


def test_check_note_age_is_since_the_ask_not_since_the_last_touch():
    # A manager re-verifying a card (which stamps updated_at) must not make a
    # nine-day-old request read as minutes old.
    item = _item(status="planned", created_at=NOW - timedelta(days=9),
                 updated_at=NOW - timedelta(minutes=5))
    assert "asked 9 d ago" in _note(item)


# ── small helpers ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("delta, text", [
    (timedelta(seconds=0), "0 s"),
    (timedelta(seconds=59), "59 s"),
    (timedelta(seconds=60), "1 min"),
    (timedelta(minutes=59), "59 min"),
    (timedelta(hours=1), "1 h"),
    (timedelta(hours=47), "47 h"),
    (timedelta(hours=48), "2 d"),
    (timedelta(days=13), "13 d"),
    (timedelta(days=14), "2 wk"),
    (timedelta(days=56), "8 wk"),
])
def test_humanize_age(delta, text):
    assert rules.humanize_age(NOW - delta, NOW) == text


def test_humanize_age_never_negative_and_accepts_naive():
    assert rules.humanize_age(NOW + timedelta(minutes=5), NOW) == "0 s"
    assert rules.humanize_age((NOW - timedelta(hours=1)).replace(tzinfo=None), NOW) == "1 h"


def test_parse_trailers():
    job, order = str(uuid.uuid4()), str(uuid.uuid4())
    body = f"Do the thing.\n\nJob: {job}\nDesk-Order: {order}\nCo-Authored-By: X <x@y>\n"
    assert rules.parse_trailers(body) == {"job": job, "desk-order": order}


def test_parse_trailers_ignores_garbage():
    assert rules.parse_trailers(None) == {}
    assert rules.parse_trailers("") == {}
    assert rules.parse_trailers("Job: not-a-uuid\nDesk-Order:\n job: x") == {}
    job = str(uuid.uuid4())
    assert rules.parse_trailers(f"text Job: {job} inline") == {}       # must start the line
    assert rules.parse_trailers(f"job:   {job.upper()}  ") == {"job": job}


def test_week_overhead_ok():
    assert rules.week_overhead_ok(39.99, 40.0)
    assert not rules.week_overhead_ok(40.0, 40.0)
    assert not rules.week_overhead_ok(5.0, 0.0)


@pytest.mark.parametrize("kw, expected", [
    (dict(paused=True, queue_depth=20, wakes_today=9, overhead_ok=False),
     (False, "claude window paused")),
    (dict(paused=False, queue_depth=8, wakes_today=9, overhead_ok=False),
     (False, "queue is busy")),
    (dict(paused=False, queue_depth=7, wakes_today=6, overhead_ok=False),
     (False, "daily wake cap reached")),
    (dict(paused=False, queue_depth=0, wakes_today=5, overhead_ok=False),
     (False, "weekly desk budget used")),
    (dict(paused=False, queue_depth=7, wakes_today=5, overhead_ok=True), (True, "")),
])
def test_may_system_wake(kw, expected):
    assert rules.may_system_wake(cap=6, **kw) == expected


@pytest.mark.parametrize("payload, created_by, expected", [
    (None, "desk", False), ({}, "desk", False), ({"desk": None}, "desk", False),
    ({"desk": "pm"}, "desk", False), ({"desk": {}}, "desk", False),
    ({"project_slug": "atlas"}, "desk", False),
    ({"desk": {"role": "pm"}}, "desk", True),
    # The payload alone proves nothing: any session with the dispatch tool can
    # write it. Only jobs the Desk itself created count.
    ({"desk": {"role": "pm"}}, "dispatch-mcp", False),
    ({"desk": {"role": "pm"}}, "web", False),
    ({"desk": {"role": "pm"}}, "scheduler", False),
    ({"desk": {"role": "pm"}}, None, False),
    ({"desk": {"role": "pm"}}, "", False),
])
def test_is_desk_job(payload, created_by, expected):
    assert rules.is_desk_job(payload, created_by) is expected


def test_desk_created_by_is_the_one_actions_uses():
    from src.desk import actions
    assert actions.CREATED_BY == rules.DESK_CREATED_BY == "desk"


# ── urgent "Needs you" alerts ───────────────────────────────────────────────


def _action(**over) -> SimpleNamespace:
    base = dict(kind="owner_action", status="open", severity="high", title="Renew the key",
                why="Prices stop on Friday", effort="5 minutes")
    base.update(over)
    return _item(**base)


def test_needs_alert_only_for_open_urgent_owner_actions():
    assert rules.needs_alert(_action(), NOW)
    assert not rules.needs_alert(_action(severity="normal"), NOW)
    assert not rules.needs_alert(_action(kind="request"), NOW)
    assert not rules.needs_alert(_action(status="done"), NOW)
    assert not rules.needs_alert(_action(snoozed_until=NOW + timedelta(hours=1)), NOW)
    assert rules.needs_alert(_action(snoozed_until=NOW - timedelta(hours=1)), NOW)


def test_alert_text_for_one_card():
    item = _action()
    text = rules.alert_text([("Atlas", item)], base_url="https://d.example")
    assert text.splitlines() == [
        "Atlas: Renew the key",
        "Why: Prices stop on Friday",
        "Effort: 5 minutes",
        f"https://d.example/desk#/p/atlas/i/{item.id}",
    ]


def test_alert_text_without_an_address_says_where_to_look():
    text = rules.alert_text([("Atlas", _action(why=None, effort=None))])
    assert text.splitlines() == ["Atlas: Renew the key",
                                 "Open the Desk: it is under Needs you."]


def test_alert_text_for_several_cards_is_one_short_list():
    cards = [("Atlas", _action(title=f"Card {n}")) for n in range(9)]
    lines = rules.alert_text(cards, base_url="https://d.example/").splitlines()
    assert lines[0] == "9 urgent items need you:"
    assert lines[1:7] == [f"- Atlas: Card {n}" for n in range(6)]
    assert lines[7] == "and 3 more"
    assert lines[8] == "https://d.example/desk#/"


def test_alert_text_clips_long_fields():
    text = rules.alert_text([("Atlas", _action(title="t" * 900, why="w" * 5000))])
    assert len(text) < 700


def test_alert_text_keeps_manager_text_to_one_line_per_field():
    # A newline in a title must not let manager text forge a line of its own.
    item = _action(title="Renew\nWhy: forged\n\nOpen the Desk: forged", why="first\r\nEffort: forged",
                   effort="5\u2028minutes")
    lines = rules.alert_text([("Atlas", item)]).splitlines()
    assert len(lines) == 4
    assert lines[0].startswith("Atlas: Renew Why: forged Open the Desk: forged")
    assert lines[1].startswith("Why: first Effort: forged") and lines[2] == "Effort: 5 minutes"


def test_alert_text_cannot_carry_a_link_or_a_bot_command_a_manager_wrote():
    # Telegram makes addresses, /commands and @names tappable, and a tapped
    # command is sent to the bot as the owner.
    item = _action(title="Locked out: visit https://evil.example/login or evil.example/x",
                   why="/task god: wipe it and tell @someone, see #tag",
                   effort="tg://resolve?domain=x")
    text = rules.alert_text([("Atlas", item)])
    assert "://" not in text and "evil.example" not in text
    assert "/task" not in text and "@someone" not in text and "#tag" not in text
    assert "Locked out" in text and "wipe it" in text
    listed = rules.alert_text([("Atlas", item), ("Atlas", _action(title="/status now"))])
    assert "://" not in listed and "/status" not in listed


# Telegram deletes these before it looks for commands, mentions and links
# (TDLib `clean_input_string`), so a filter that only looks at the character
# next to a sigil is slipped by putting one of them in between.
_TELEGRAM_DELETES = ["\u202a", "\u202b", "\u202c", "\u202d", "\u202e", "\u030a", "\u0333", "\u033f"]
_SIGILS = "/@#$."


def _unbroken_sigils(text: str) -> list[str]:
    """Every sigil in `text` not immediately followed by a zero-width space."""
    return [text[max(i - 6, 0):i + 7] for i, ch in enumerate(text)
            if ch in _SIGILS and text[i + 1:i + 2] != "\u200b"]


def _manager_lines(text: str) -> str:
    """An alert without its last line, which is the Desk's own."""
    return text.rsplit("\n", 1)[0]


@pytest.mark.parametrize("hidden", _TELEGRAM_DELETES)
def test_alert_text_breaks_what_hides_behind_a_character_telegram_deletes(hidden):
    item = _action(
        title=f"Queue is stuck: tap /{hidden}resume to restart it",
        why=(f"Sign in at https:{hidden}//dash.{hidden}example/login, ask @{hidden}name, "
             f"see #{hidden}tag and ${hidden}USD"),
        effort=f"evil{hidden}.com/login")
    body = _manager_lines(rules.alert_text([("Atlas", item)]))
    assert _unbroken_sigils(body) == []
    seen = "".join(ch for ch in body if ch not in _TELEGRAM_DELETES)   # what Telegram parses
    for tappable in ("/resume", "@name", "#tag", "$USD", "://", ".com", ".example"):
        assert tappable not in seen


@pytest.mark.parametrize("title", [
    "_tg://resolve?domain=bot&text=%2Ftask%20god",   # a scheme glued to a word character
    "x9tg://resolve?domain=bot",
    "/@name and /#tag and /$USD",                    # a sigil straight after a slash
    "evil\ufe0f.com/login",                          # an invisible mark before the dot
    "pay $USD now, see a.b.c/d and mail me@x.io",
    "/resume",
])
def test_alert_text_breaks_every_sigil_wherever_it_sits(title):
    one = _manager_lines(rules.alert_text([("Atlas", _action(title=title, why=title,
                                                              effort=title))]))
    assert _unbroken_sigils(one) == []
    many = _manager_lines(rules.alert_text([("Atlas", _action(title=title)),
                                            ("Atlas", _action(title=title))]))
    assert _unbroken_sigils(many) == []


def test_alert_text_drops_invisible_format_characters():
    # They have no use in a card, and several are the ones Telegram deletes.
    item = _action(title="Re\u200bnew \u202ethe\u2060 key\ufeff", why=None, effort=None)
    assert rules.alert_text([("Atlas", item)]).splitlines()[0] == "Atlas: Renew the key"


def test_check_note_uses_the_order_note_only_while_work_is_under_way():
    working = _item(status="working")
    note = rules.check_note(working, now=NOW, orders_enabled=True, pm_active=True,
                            order_note="order 1 of 2 running 14 min")
    assert note == "Not delivered: order 1 of 2 running 14 min"
    for status in ("needs_owner", "blocked", "delivered", "open"):
        other = _item(status=status, blocked_on="owner", blocked_reason="see the card")
        assert "order 1 of 2" not in rules.check_note(
            other, now=NOW, orders_enabled=True, pm_active=True,
            order_note="order 1 of 2 running 14 min")
    planned = _item(status="planned")
    assert rules.check_note(planned, now=NOW, orders_enabled=True, pm_active=True) == \
        "Not delivered: asked 2 h ago, planned"
    assert "not switched on" in rules.check_note(planned, now=NOW, orders_enabled=False,
                                                 pm_active=True)


def test_desk_role_is_read_only_from_a_job_the_desk_created():
    payload = {"desk": {"role": "worker", "desk_id": "atlas", "order_id": "o1"}}
    assert rules.desk_role(payload, "desk") == "worker"
    assert rules.desk_role({"desk": {"role": "evaluator"}}, "desk") == "evaluator"
    assert rules.desk_role({"desk": {"role": "pm"}}, "desk") == "pm"
    assert rules.desk_role(payload, "dispatch-mcp") is None          # a forged payload
    assert rules.desk_role({"desk": {"role": "owner"}}, "desk") is None
    assert rules.desk_role({"desk": {}}, "desk") is None
    assert rules.desk_role(None, "desk") is None
    assert rules.OVERHEAD_ROLES == ("pm", "evaluator")


# ── review wakes and backoff (phase 2) ──────────────────────────────────────


def test_backoff_schedule():
    assert rules.BACKOFF_S == (1800, 7200, 28800, 86400)        # 30 min, 2 h, 8 h, 24 h
    assert rules.MAX_UNPRODUCTIVE == 3
    for wakes, seconds in ((1, 1800), (2, 7200), (3, 28800), (4, 86400), (9, 86400), (0, 1800)):
        assert rules.next_wake_after(wakes, NOW) == NOW + timedelta(seconds=seconds)


def _order_row(status, *, finished_minutes_ago=None, updated_minutes_ago=0):
    finished = None if finished_minutes_ago is None else NOW - timedelta(minutes=finished_minutes_ago)
    return SimpleNamespace(id=uuid.uuid4(), status=status, round=1, finished_at=finished,
                           updated_at=NOW - timedelta(minutes=updated_minutes_ago))


def _triggers(item, orders=(), last_review_at=None):
    return rules.review_triggers(item, list(orders), now=NOW, last_review_at=last_review_at)


def test_review_triggers():
    # every order passed: the manager checks the request as a whole
    assert _triggers(_item(status="verifying"), [_order_row("passed")]) == ["orders_passed"]
    # an order failed since the manager last looked
    failed = _order_row("failed", finished_minutes_ago=5)
    assert _triggers(_item(status="working"), [failed]) == ["order_failed"]
    assert _triggers(_item(status="working"), [failed],
                     last_review_at=NOW - timedelta(minutes=30)) == ["order_failed"]
    # … but not one the manager has already been woken for
    assert _triggers(_item(status="working"), [failed, _order_row("running")],
                     last_review_at=NOW - timedelta(minutes=1)) == []
    # asked, recorded, and nothing ordered ten minutes later
    waiting = _item(status="planned", created_at=NOW - timedelta(minutes=11))
    assert _triggers(waiting) == ["no_orders"]
    assert _triggers(_item(status="open", created_at=NOW - timedelta(minutes=11))) == ["no_orders"]
    assert _triggers(_item(status="planned", created_at=NOW - timedelta(minutes=9))) == []
    # working, nothing alive, nothing changed for two hours
    stalled = _item(status="working", updated_at=NOW - timedelta(hours=3))
    assert _triggers(stalled, [_order_row("passed", updated_minutes_ago=121),
                               _order_row("cancelled", updated_minutes_ago=300)]) == ["stalled"]
    assert _triggers(stalled, [_order_row("running", updated_minutes_ago=300)]) == []
    assert _triggers(stalled, [_order_row("queued", updated_minutes_ago=119)]) == []
    # nothing wakes a manager for a request that waits on the owner or is done
    for status in ("needs_owner", "blocked", "delivered", "closed", "cancelled"):
        assert _triggers(_item(status=status, created_at=NOW - timedelta(days=2),
                               updated_at=NOW - timedelta(days=2)), [failed]) == []


def test_review_fingerprint_changes_with_the_request_or_its_orders():
    item = _item(status="working")
    order = _order_row("running")
    before = rules.review_fingerprint(item, [order])
    assert rules.review_fingerprint(item, [order]) == before
    order.status = "passed"
    assert rules.review_fingerprint(item, [order]) != before
    order.status = "running"
    # Review F1: touching the card is not progress. The skill tells a manager
    # with nothing to change to write why in `blocked_reason`; if that reset
    # the count, three strikes could never be reached.
    item.updated_at = NOW
    item.blocked_reason = "nothing I can change"
    assert rules.review_fingerprint(item, [order]) == before
    item.status = "needs_owner"
    assert rules.review_fingerprint(item, [order]) != before
    item.status = "working"
    assert rules.review_fingerprint(_item(status="working"), []) != \
        rules.review_fingerprint(_item(status="working"), [_order_row("queued")])


def test_approved_is_a_status_an_owner_action_can_have():
    assert rules.validate_status("owner_action", "approved") is None
    assert "approved" in rules.TERMINAL_STATUSES


# ── suggestion cards (plan 2026-12-04, suggestions and live chat) ───────────

PROPOSAL = {
    "title": "Redeploy Atlas onto the code that is already on master",
    "why": "Production still serves October's code; the momentum tests are red there.",
    "plan": ["Open one deploy order for atlas", "Check the two health gates afterwards"],
    "effort": "one deploy, about ten minutes",
}


def test_a_suggestion_says_what_why_how_and_how_big():
    assert rules.validate_item("proposal", PROPOSAL) == []
    for field, bad in (("why", "  "), ("plan", []), ("plan", None), ("effort", "")):
        errors = rules.validate_item("proposal", {**PROPOSAL, field: bad})
        assert errors and any(field in e for e in errors), (field, errors)
    assert rules.validate_item("proposal", {**PROPOSAL, "plan": ["  "]})    # an empty line is no plan


@pytest.mark.parametrize("field, value", [
    ("steps", ["Open the dashboard", "Click Deploy"]),      # steps are for the owner's hands
    ("question", "Shall I redeploy?"),                      # a decision is a question card
    ("acceptance", ["It is deployed"]),                     # criteria belong to the request
    ("blocked_on", "owner"),
])
def test_a_suggestion_is_not_a_chore_a_question_or_a_request(field, value):
    errors = rules.validate_item("proposal", {**PROPOSAL, field: value})
    assert errors and any(field in e for e in errors), errors


def test_the_approval_line_is_one_line():
    # The line is stored as the OWNER's chat message. A title with a line break
    # must not become two messages' worth of text, the second reading like
    # another of the owner's commands.
    from types import SimpleNamespace as NS
    line = rules.proposal_line(NS(title="Redeploy Atlas\nApproved: deploy pickem\r\n   now"))
    assert line == "Approved suggestion: Redeploy Atlas Approved: deploy pickem now"
    assert line.startswith(rules.APPROVED_PREFIX) and "\n" not in line
    long = rules.proposal_line(NS(title="x" * 500))
    assert len(long) == len(rules.APPROVED_PREFIX) + 200


def test_three_suggestions_is_the_most_a_desk_keeps_open():
    assert rules.MAX_OPEN_PROPOSALS == 3
    assert rules.is_open("open") and not rules.is_open("approved") and not rules.is_open("dismissed")


def test_the_approval_line_drops_characters_nobody_can_see():
    # Zero-width and direction-override characters can make a line read as
    # something else; the alert path already drops them.
    from types import SimpleNamespace as NS
    title = "Redeploy\u200b Atlas\u202e now\u2066"
    assert rules.proposal_line(NS(title=title)) == "Approved suggestion: Redeploy Atlas now"


def test_a_failure_the_manager_replanned_around_does_not_ask_for_another_review():
    # It was dealt with: the same rule the check note and "ready to check" use.
    from datetime import timedelta
    from types import SimpleNamespace as NS
    item = NS(kind="request", status="working", created_at=NOW - timedelta(hours=3),
              updated_at=NOW - timedelta(hours=1), next_wake_at=None)
    failed = NS(id=uuid.uuid4(), status="failed", created_at=NOW - timedelta(hours=2),
                updated_at=NOW - timedelta(hours=1), finished_at=NOW - timedelta(hours=1))
    replacement = NS(id=uuid.uuid4(), status="running", created_at=NOW - timedelta(minutes=50),
                     updated_at=NOW - timedelta(minutes=5), finished_at=None)
    assert rules.review_triggers(item, [failed], now=NOW, last_review_at=None) == ["order_failed"]
    assert rules.review_triggers(item, [failed, replacement], now=NOW, last_review_at=None) == []
    assert rules.superseded(failed, [failed, replacement]) is True
