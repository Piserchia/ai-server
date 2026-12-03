"""Pure shaping of ledger rows into the JSON the Desk app reads."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from src.desk import views
from src.desk.config import load_desks

REPO = Path(__file__).resolve().parent.parent
DESKS = load_desks(REPO / "desk.yml")
NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)


def _item(**over) -> SimpleNamespace:
    base = dict(
        id=uuid.uuid4(), desk_id="atlas", kind="request", title="Add a chart", body=None,
        status="open", blocked_on=None, blocked_reason=None, acceptance=None, plan=None,
        steps=None, question=None, answer=None, why=None, unblocks=None, effort=None,
        severity="normal", source="owner", source_ref=None, parent_id=None, check_note=None,
        checked_at=None, snoozed_until=None, as_of=NOW - timedelta(hours=3),
        created_at=NOW - timedelta(days=1), updated_at=NOW - timedelta(hours=3),
        closed_at=None, created_by="owner")
    base.update(over)
    return SimpleNamespace(**base)


def _manager(**over) -> SimpleNamespace:
    base = dict(id=uuid.uuid4(), desk_id="atlas", name="Ledger", persona="Dry.",
                generation=1, status="active", brief=None, last_intake_at=None,
                last_standup_at=None, failed_streak=0, model=None)
    base.update(over)
    return SimpleNamespace(**base)


def _delivery(**over) -> SimpleNamespace:
    base = dict(id=uuid.uuid4(), desk_id="atlas", item_id=None, what="Chart added",
                why="asked", why_source="owner message", evidence=None, lanes=None,
                source="session", live=None, cost_usd_list=None, feedback=None,
                delivered_at=NOW - timedelta(days=2))
    base.update(over)
    return SimpleNamespace(**base)


def _job(**over) -> SimpleNamespace:
    base = dict(id=uuid.uuid4(), kind="atlas-build", status="completed",
                created_at=NOW - timedelta(hours=5), completed_at=NOW - timedelta(hours=4),
                cost_usd_list=1.2345, resolved_provider="anthropic",
                resolved_model="claude-opus-4-8", terminal_reason="ok",
                result={"summary": "s" * 900}, error_message=None,
                payload={"project_slug": "atlas"})
    base.update(over)
    return SimpleNamespace(**base)


FLEET = views.build_fleet(paused=False, paused_until=None, queue_depth=0,
                          providers_enabled=frozenset({"anthropic", "codex"}),
                          gpt_paused=False, overhead_usd=12.0, budget_usd=40.0,
                          desk_enabled=True)


def test_card_shape_and_ages():
    card = views.card(_item(check_note="Not delivered: recorded 1 d ago, not planned yet"), NOW)
    assert card["as_of_age"] == "3 h" and card["age"] == "24 h"
    assert card["as_of"] == "2026-12-02T09:00:00+00:00"
    assert card["snoozed"] is False and card["open"] is True
    assert card["column"] == "working"
    assert card["check_note"].startswith("Not delivered")
    assert isinstance(card["id"], str)
    json.dumps(card)                                    # every value is JSON-ready


def test_fleet_shape():
    assert FLEET == {
        "claude": {"state": "ok", "paused_until": None, "queue": 0},
        "gpt": {"state": "on"},
        "grok": {"state": "off"},
        "overhead": {"week_usd": 12.0, "budget_usd": 40.0},
        "desk_enabled": True,
    }
    paused = views.build_fleet(paused=True, paused_until=NOW, queue_depth=4,
                               providers_enabled=frozenset({"anthropic"}), gpt_paused=False,
                               overhead_usd=0, budget_usd=40, desk_enabled=False)
    assert paused["claude"] == {"state": "paused", "paused_until": NOW.isoformat(), "queue": 4}
    assert paused["gpt"] == {"state": "off"} and paused["desk_enabled"] is False
    held = views.build_fleet(paused=False, paused_until=None, queue_depth=0,
                             providers_enabled=frozenset({"anthropic", "codex"}),
                             gpt_paused=True, overhead_usd=0, budget_usd=40, desk_enabled=True)
    assert held["gpt"] == {"state": "paused"}


def test_home_orders_needs_you_and_hides_snoozed():
    old_normal = _item(kind="owner_action", title="old normal",
                       created_at=NOW - timedelta(days=9))
    new_high = _item(kind="owner_action", title="new high", severity="high",
                     desk_id="platform", created_at=NOW - timedelta(hours=1))
    snoozed = _item(kind="owner_action", title="snoozed",
                    snoozed_until=NOW + timedelta(days=1))
    home = views.build_home(
        desks=DESKS, managers=[_manager(last_intake_at=NOW - timedelta(hours=2))],
        needs_you=[old_normal, snoozed, new_high],
        counts={"atlas": {"working": 3, "blocked": 1, "shipped": 5,
                          "last_shipped_at": NOW - timedelta(days=1)}},
        fleet=FLEET, now=NOW)
    assert [c["title"] for c in home["needs_you"]] == ["new high", "old normal"]
    assert home["needs_you"][0]["desk_label"] == "The Server"
    assert home["needs_you"][1]["desk_label"] == "Atlas"
    assert [d["id"] for d in home["desks"]] == list(DESKS)
    atlas = home["desks"][0]
    assert atlas["label"] == "Atlas" and atlas["active"] is True
    assert (atlas["working"], atlas["blocked"], atlas["shipped_7d"]) == (3, 1, 5)
    assert atlas["last_shipped_age"] == "24 h"
    assert atlas["pm"] == {"desk_id": "atlas", "name": "Ledger", "voice": "Dry.",
                           "generation": 1, "status": "active", "briefed": True,
                           "last_looked_at": (NOW - timedelta(hours=2)).isoformat(),
                           "last_looked_age": "2 h", "failed_streak": 0}
    pickem = next(d for d in home["desks"] if d["id"] == "pickem")
    assert pickem["pm"] is None and pickem["working"] == 0
    assert pickem["last_shipped_age"] is None
    assert home["fleet"] is FLEET and home["generated_at"] == NOW.isoformat()


def test_manager_out_last_looked_is_the_later_of_intake_and_standup():
    out = views.manager_out(_manager(last_intake_at=NOW - timedelta(days=3),
                                     last_standup_at=NOW - timedelta(hours=5)), NOW)
    assert out["last_looked_age"] == "5 h" and out["briefed"] is True
    never = views.manager_out(_manager(), NOW)
    assert never["briefed"] is False and never["last_looked_age"] is None
    assert views.manager_out(None, NOW) is None


def test_project_columns():
    items = [
        _item(title="open request"),
        _item(title="planned", status="planned"),
        _item(title="stream", kind="workstream", status="working"),
        _item(title="stuck", status="blocked", blocked_on="quota"),
        _item(title="needs me", status="needs_owner"),
        _item(title="shipped", status="delivered"),
        _item(title="act", kind="owner_action"),
        _item(title="later", kind="owner_action", snoozed_until=NOW + timedelta(days=2)),
    ]
    project = views.build_project(
        desk=DESKS["atlas"], manager=_manager(), items=items,
        deliveries=[_delivery()], messages=[], commits=[], jobs=[_job()],
        problems=[SimpleNamespace(created_at=NOW - timedelta(hours=3), data={
            "repo": "atlas", "problem": "git fetch failed: no route"}),
            SimpleNamespace(created_at=NOW - timedelta(hours=9), data={
                "repo": "atlas", "problem": "git fetch failed: no route"}),
            SimpleNamespace(created_at=NOW - timedelta(hours=5), data=None)],
        pm_busy=True, now=NOW)
    # one line per distinct problem, the most recent sighting
    assert project["activity"]["problems"] == [
        {"repo": "atlas", "problem": "git fetch failed: no route", "age": "3 h"}]
    assert {c["title"] for c in project["working"]} == {"open request", "planned", "stream"}
    assert {c["title"] for c in project["blocked"]} == {"stuck", "needs me"}
    assert [c["title"] for c in project["needs_you"]] == ["act"]
    assert project["snoozed_count"] == 1
    assert [d["what"] for d in project["delivered"]] == ["Chart added"]
    assert project["delivered"][0]["age"] == "2 d"
    assert project["suggests"] == [] and project["pm_busy"] is True
    assert project["desk"] == {"id": "atlas", "label": "Atlas", "projects": ["atlas"]}
    assert set(project["activity"]) == {"commits", "jobs", "problems"}


def test_job_out_never_says_spent():
    out = views.job_out(_job())
    assert out["cost_usd_list"] == 1.23 and len(out["summary"]) == 200
    assert out["lane"] == "anthropic/claude-opus-4-8" and out["desk_mode"] is None
    blob = json.dumps(views.build_project(
        desk=DESKS["atlas"], manager=_manager(), items=[], deliveries=[_delivery()],
        messages=[], commits=[], jobs=[_job()], problems=[], pm_busy=False,
        now=NOW)).lower()
    blob += json.dumps(FLEET).lower()
    assert "spent" not in blob and "billed" not in blob
    pm = views.job_out(_job(kind="pm", cost_usd_list=None, result=None, payload={
        "desk": {"role": "pm", "desk_id": "atlas", "mode": "standup"}}))
    assert pm["desk_mode"] == "standup" and pm["cost_usd_list"] is None
    assert pm["summary"] is None


def test_message_and_commit_out():
    message = SimpleNamespace(id=uuid.uuid4(), author="owner", body="hi", item_id=None,
                              job_id=None, created_at=NOW, answered_at=None)
    assert views.message_out(message) == {
        "id": str(message.id), "author": "owner", "body": "hi", "item_id": None,
        "job_id": None, "created_at": NOW.isoformat(), "answered": False}
    commit = SimpleNamespace(sha="a" * 40, repo="atlas", author="A", subject="s",
                             committed_at=NOW, job_id=None)
    assert views.commit_out(commit, NOW)["sha"] == "a" * 10
