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
                feedback_note=None, delivered_at=NOW - timedelta(days=2))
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
        "work": {"week_usd": 0.0},
        "desk_enabled": True,
    }
    busy = views.build_fleet(paused=False, paused_until=None, queue_depth=0,
                             providers_enabled=frozenset({"anthropic"}), gpt_paused=False,
                             overhead_usd=3, budget_usd=40, desk_enabled=True,
                             work_week_usd=17.456)
    assert busy["work"] == {"week_usd": 17.46}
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


# ── phase 2: orders, approvals, feedback ────────────────────────────────────


def _order(**over) -> SimpleNamespace:
    base = dict(id=uuid.uuid4(), item_id=uuid.uuid4(), desk_id="atlas", kind="pm-worker",
                lane="claude", title="Add the chart", brief="b", acceptance=["renders"],
                evaluator="pm-evaluate", eval_focus="code", status="running", round=1,
                max_rounds=2, job_id=None, eval_job_id=None, job_ids=[], model=None,
                verdict=None, findings=None, evidence=None, depends_on=None,
                cost_usd_list=None, created_at=NOW - timedelta(hours=2),
                updated_at=NOW - timedelta(minutes=14), finished_at=None)
    base.update(over)
    return SimpleNamespace(**base)


def test_card_says_when_it_carries_an_approval():
    request_id = uuid.uuid4()
    spend = _item(kind="owner_action", source_ref=f"desk:spend:{request_id}")
    deploy = _item(kind="owner_action", source_ref=f"desk:deploy:{request_id}")
    plain = _item(kind="owner_action", source_ref="docs/OWNER.md#D3")
    done = _item(kind="owner_action", source_ref=f"desk:deploy:{request_id}", status="approved")
    assert views.card(spend, NOW)["approvable"] == "spend"
    assert views.card(deploy, NOW)["approvable"] == "deploy"
    assert views.card(plain, NOW)["approvable"] is None
    assert views.card(done, NOW)["approvable"] is None          # nothing left to approve
    assert views.card(_item(source_ref=f"desk:deploy:{request_id}"), NOW)["approvable"] is None


def test_order_out_shows_the_round_the_verdict_and_the_jobs():
    worker, evaluator = _job(kind="pm-worker", cost_usd_list=6.0), _job(
        kind="pm-evaluate", status="running", completed_at=None, cost_usd_list=None)
    order = _order(status="evaluating", round=2, verdict="fail", findings=["Empty chart"],
                   evidence={"verdict_round": 1, "tests": [{"command": "pytest -q", "exit": 0,
                                                            "tail": "412 passed"}],
                             "held": None},
                   job_ids=[{"job": str(worker.id), "role": "worker", "round": 2},
                            {"job": str(evaluator.id), "role": "evaluator", "round": 2}])
    commit = SimpleNamespace(sha="a" * 40, subject="Add the chart", repo="atlas",
                             author="worker", committed_at=NOW - timedelta(minutes=30))
    out = views.order_out(order, {worker.id: worker, evaluator.id: evaluator}, [commit], NOW,
                          sequence=2)
    assert (out["sequence"], out["title"], out["status"], out["round"]) == (
        2, "Add the chart", "evaluating", 2)
    assert out["verdict"] is None            # round 1's verdict is not round 2's
    assert out["last_findings"] == ["Empty chart"]
    assert out["tests"] == [{"command": "pytest -q", "exit": 0, "tail": "412 passed"}]
    assert [(j["role"], j["round"], j["status"]) for j in out["jobs"]] == [
        ("worker", 2, "completed"), ("evaluator", 2, "running")]
    assert out["jobs"][0]["cost_usd_list"] == 6.0 and out["jobs"][0]["id"] == str(worker.id)
    assert out["commits"] == [{"sha": "aaaaaaaaaa", "subject": "Add the chart",
                               "age": "30 min"}]
    assert out["updated_age"] == "14 min" and out["lane"] == "claude"
    held = views.order_out(_order(status="queued", evidence={"held": "the Claude window is paused"}),
                           {}, [], NOW, sequence=1)
    assert held["held"] == "the Claude window is paused" and held["jobs"] == []
    failed = views.order_out(_order(status="failed", evidence={
        "failed_reason": "the evaluator failed it in round 2"}), {}, [], NOW, sequence=1)
    assert failed["failed_reason"] == "the evaluator failed it in round 2"


def test_build_item_carries_orders_and_what_the_request_has_cost():
    request = _item(status="working")
    order = _order(item_id=request.id)
    out = views.build_item(item=request, desk=DESKS["atlas"], waiting_on=[], now=NOW,
                           orders=[views.order_out(order, {}, [], NOW, sequence=1)],
                           spend={"usd_list": 12.5, "limit_usd": 25.0})
    assert [o["title"] for o in out["orders"]] == ["Add the chart"]
    assert out["spend"] == {"usd_list": 12.5, "limit_usd": 25.0}
    bare = views.build_item(item=request, desk=DESKS["atlas"], waiting_on=[], now=NOW)
    assert bare["orders"] == [] and bare["spend"] is None


def test_delivery_card_carries_the_owners_feedback():
    out = views.delivery_card(_delivery(feedback=-1, feedback_note="wrong week"), NOW)
    assert out["feedback"] == -1 and out["feedback_note"] == "wrong week"
    assert views.delivery_card(_delivery(), NOW)["feedback"] is None


# ── suggestion cards (plan 2026-12-04, task A4) ─────────────────────────────


def _suggestion(**over):
    base = dict(kind="proposal", title="Redeploy Atlas onto the code already on master",
                why="Production still serves October's code.",
                plan=["Open one deploy order for atlas", "Check the two health gates"],
                effort="one deploy, about ten minutes", unblocks="the momentum page",
                source="pm", created_by="pm:Ledger", created_at=NOW - timedelta(hours=5))
    base.update(over)
    return _item(**base)


def test_a_suggestion_card_says_what_why_how_and_how_big():
    item = _suggestion()
    out = views.suggestion_card(item, NOW, desk=DESKS["atlas"], manager=_manager())
    assert out == {
        "id": str(item.id), "desk_id": "atlas", "desk_label": "Atlas", "manager": "Ledger",
        "title": item.title, "why": item.why, "plan": item.plan, "effort": item.effort,
        "unblocks": item.unblocks, "age": views._age(item.created_at, NOW)}
    json.dumps(out)
    bare = views.suggestion_card(_suggestion(plan=None, unblocks=None), NOW,
                                 desk=None, manager=None)
    assert bare["plan"] == [] and bare["desk_label"] == "atlas" and bare["manager"] is None


def test_the_project_page_lists_its_open_suggestions_and_nothing_else_shows_them():
    mine = _suggestion()
    items = [mine, _suggestion(title="approved", status="approved"),
             _suggestion(title="dismissed", status="dismissed"),
             _item(title="act", kind="owner_action"), _item(title="open request")]
    project = views.build_project(
        desk=DESKS["atlas"], manager=_manager(), items=items, deliveries=[], messages=[],
        commits=[], jobs=[], problems=[], pm_busy=False, now=NOW)
    assert [s["title"] for s in project["suggests"]] == [mine.title]
    assert project["suggests"][0]["manager"] == "Ledger"
    shown_elsewhere = [c["title"] for c in project["needs_you"] + project["working"]
                       + project["blocked"]]
    assert mine.title not in shown_elsewhere and "approved" not in shown_elsewhere


def test_home_lists_every_desks_open_suggestions_newest_first():
    old = _suggestion(title="older", created_at=NOW - timedelta(days=3))
    new = _suggestion(title="newer", desk_id="platform", created_at=NOW - timedelta(hours=1))
    closed = _suggestion(title="closed", status="dismissed")
    home = views.build_home(
        desks=DESKS, managers=[_manager(), _manager(desk_id="platform", name="Alfred")],
        needs_you=[], suggestions=[old, closed, new], counts={}, fleet=FLEET, now=NOW)
    assert [(s["title"], s["desk_label"], s["manager"]) for s in home["suggests"]] == [
        ("newer", "The Server", "Alfred"), ("older", "Atlas", "Ledger")]
    rows = {d["id"]: d for d in home["desks"]}
    assert rows["atlas"]["suggests"] == 1 and rows["platform"]["suggests"] == 1
    assert rows["pickem"]["suggests"] == 0
