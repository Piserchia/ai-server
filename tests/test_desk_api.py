"""/api/desk/* and the app's file route."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.config import settings
from src.desk import actions
from src.desk.config import load_desks
from src.gateway import desk_api, web
from tests.desk_fakes import FakeStore

REPO = Path(__file__).resolve().parent.parent
DESKS = load_desks(REPO / "desk.yml")
OWNER_ACTION = {"title": "Rotate the keys", "why": "leaked", "unblocks": "the deploy",
                "steps": ["do it"], "source_ref": "ctx:40", "effort": "5 min"}


@pytest.fixture
def ledger(monkeypatch, fake_redis):
    fake = FakeStore()

    async def not_paused():
        return False, None, ""

    async def lane_ok(provider):
        return False, None, ""

    for module in (desk_api, actions):
        monkeypatch.setattr(module, "store", fake)
        monkeypatch.setattr(module, "load_desks", lambda: DESKS)
        monkeypatch.setattr(module, "redis", fake_redis)
    monkeypatch.setattr(actions, "async_session", fake.session_factory())
    monkeypatch.setattr(desk_api.quota, "is_paused", not_paused)
    monkeypatch.setattr(desk_api.quota, "is_provider_paused", lane_ok)
    monkeypatch.setattr(settings, "desk_enabled", True)
    monkeypatch.setattr(settings, "desk_weekly_budget_usd", 40.0)
    monkeypatch.setattr(settings, "desk_owner_wakes_per_day", 30)
    monkeypatch.setattr(settings, "desk_request_pause_usd", 25.0)
    monkeypatch.setattr(settings, "desk_orders_enabled", True)
    monkeypatch.setattr(settings, "server_root", REPO)
    fake.redis = fake_redis
    return fake


@pytest.fixture
def client(ledger):
    # Both checks: the Desk's routes use require_owner, `/` is web.py's own
    # route. The deploy gate runs with production's WEB_AUTH_TOKEN exported, so
    # a test that relied on the token being empty would fail there.
    web.app.dependency_overrides[desk_api.require_owner] = lambda: None
    web.app.dependency_overrides[web._check_auth] = lambda: None
    try:
        yield TestClient(web.app, follow_redirects=False)
    finally:
        web.app.dependency_overrides.pop(desk_api.require_owner, None)
        web.app.dependency_overrides.pop(web._check_auth, None)


async def _seed(ledger):
    await ledger.hire_manager("atlas", "Ledger", "Dry.")
    card = await ledger.create_item("atlas", "owner_action", OWNER_ACTION, created_by="pm")
    request = await ledger.create_item("atlas", "request", {"title": "Add a chart"},
                                       created_by="owner")
    return card, request


# ── reads ───────────────────────────────────────────────────────────────────

async def test_home_ok(client, ledger):
    await _seed(ledger)
    body = client.get("/api/desk/home").json()
    assert [d["id"] for d in body["desks"]] == list(DESKS)
    assert [c["title"] for c in body["needs_you"]] == ["Rotate the keys"]
    assert body["desks"][0]["pm"]["name"] == "Ledger" and body["desks"][0]["working"] == 1
    assert body["fleet"]["claude"] == {"state": "ok", "paused_until": None, "queue": 0}
    assert body["fleet"]["overhead"] == {"week_usd": 0.0, "budget_usd": 40.0}
    assert body["fleet"]["work"] == {"week_usd": 0.0}


def test_home_requires_auth(ledger, monkeypatch):
    monkeypatch.setattr(settings, "web_auth_token", "t")
    plain = TestClient(web.app, follow_redirects=False)
    assert plain.get("/api/desk/home").status_code == 401
    assert plain.get("/desk").status_code == 401
    assert plain.get("/desk/app.js").status_code == 401
    assert plain.post("/api/desk/projects/atlas/messages", json={"body": "x"}).status_code == 401
    ok = plain.get("/api/desk/home", headers={"Authorization": "Bearer t"})
    assert ok.status_code == 200
    assert plain.get("/api/desk/home", headers={"Authorization": "Bearer no"}).status_code == 401


def test_every_desk_route_is_behind_the_owner_check():
    paths = [r for r in desk_api.router.routes]
    assert paths, "router has no routes"
    for route in paths:
        deps = [d.call for d in route.dependant.dependencies]
        assert desk_api.require_owner in deps, route.path


def test_home_503_when_ledger_missing(client, ledger):
    ledger.down = True
    resp = client.get("/api/desk/home")
    assert resp.status_code == 503
    assert resp.json()["detail"] == ("The Desk's tables are not there yet — the database "
                                     "migration has not run.")
    assert client.get("/api/desk/projects/atlas").status_code == 503


async def test_project_view(client, ledger):
    card, request = await _seed(ledger)
    await ledger.add_message("atlas", "owner", "hello")
    ledger.add_job(kind="atlas-build", payload={"project_slug": "atlas"}, status="completed")
    ledger.add_job(kind="pickem-sync", payload=None, status="completed")
    body = client.get("/api/desk/projects/atlas").json()
    assert body["pm"]["name"] == "Ledger" and body["pm_busy"] is False
    assert [c["title"] for c in body["working"]] == ["Add a chart"]
    assert [c["title"] for c in body["needs_you"]] == ["Rotate the keys"]
    assert [m["body"] for m in body["messages"]] == ["hello"]
    assert [j["kind"] for j in body["activity"]["jobs"]] == ["atlas-build"]


def test_unknown_desk_404(client):
    assert client.get("/api/desk/projects/nope").status_code == 404
    assert client.post("/api/desk/projects/nope/messages", json={"body": "x"}).status_code == 404
    assert client.get(f"/api/desk/items/{uuid.uuid4()}").status_code == 404
    assert client.get("/api/desk/items/not-a-uuid").status_code == 404
    assert client.post(f"/api/desk/items/{uuid.uuid4()}/actions",
                       json={"action": "done"}).status_code == 404
    assert client.post("/api/desk/projects/nope/manager/intake", json={}).status_code == 404


async def test_item_view_lists_what_blocks_it(client, ledger):
    card, request = await _seed(ledger)
    card.parent_id = request.id
    body = client.get(f"/api/desk/items/{request.id}").json()
    assert body["card"]["title"] == "Add a chart" and body["desk"]["label"] == "Atlas"
    assert [c["title"] for c in body["waiting_on"]] == ["Rotate the keys"]


async def test_deliveries_filter(client, ledger):
    now = datetime.now(timezone.utc)
    await ledger.add_delivery("atlas", dict(what="new", why="y", why_source="z",
                                            source="loop", delivered_at=now - timedelta(days=1)))
    await ledger.add_delivery("atlas", dict(what="old", why="y", why_source="z",
                                            source="loop", delivered_at=now - timedelta(days=40)))
    await ledger.add_delivery("pickem", dict(what="other", why="y", why_source="z",
                                             source="loop", delivered_at=now))
    assert [d["what"] for d in client.get("/api/desk/deliveries?desk=atlas").json()] == ["new"]
    assert {d["what"] for d in client.get("/api/desk/deliveries?days=90").json()} == {
        "new", "old", "other"}
    assert client.get("/api/desk/deliveries?days=0").status_code == 422


# ── writes ──────────────────────────────────────────────────────────────────

async def test_post_message_and_read_it_back(client, ledger):
    await _seed(ledger)
    resp = client.post("/api/desk/projects/atlas/messages", json={"body": "  why? "})
    assert resp.status_code == 200
    assert resp.json()["message"]["body"] == "why?" and resp.json()["pm_busy"] is True
    listed = client.get("/api/desk/projects/atlas/messages").json()
    assert [m["body"] for m in listed["messages"]] == ["why?"]
    assert len([j for j in ledger.jobs if j.kind == "pm"]) == 1


async def test_post_message_400_on_refusal(client, ledger):
    await _seed(ledger)
    resp = client.post("/api/desk/projects/atlas/messages", json={"body": "   "})
    assert resp.status_code == 400 and resp.json()["detail"] == "The message is empty."
    assert client.post("/api/desk/projects/atlas/messages", json={}).status_code == 422


async def test_post_409_when_disabled(client, ledger, monkeypatch):
    card, request = await _seed(ledger)
    monkeypatch.setattr(settings, "desk_enabled", False)
    for path, body in (("/api/desk/projects/atlas/messages", {"body": "x"}),
                       ("/api/desk/projects/atlas/manager/intake", {}),          # JSON {}
                       ("/api/desk/projects/atlas/manager/resort", {}),
                       (f"/api/desk/items/{card.id}/actions", {"action": "done"})):
        resp = client.post(path, json=body)
        assert resp.status_code == 409, path
        assert resp.json()["detail"] == "The Desk is switched off (DESK_ENABLED=0)."
    assert client.get("/api/desk/home").status_code == 200       # reads still work
    assert client.get("/api/desk/home").json()["fleet"]["desk_enabled"] is False
    assert ledger.messages == [] and card.status == "open"


async def test_action_roundtrip(client, ledger):
    card, request = await _seed(ledger)
    resp = client.post(f"/api/desk/items/{card.id}/actions", json={"action": "snooze",
                                                                   "days": 2})
    assert resp.status_code == 200 and resp.json()["card"]["snoozed"] is True
    assert client.get("/api/desk/home").json()["needs_you"] == []
    bad = client.post(f"/api/desk/items/{card.id}/actions", json={"action": "cancel"})
    assert bad.status_code == 400
    assert bad.json()["detail"] == "cancel is not available for an owner action"
    done = client.post(f"/api/desk/items/{request.id}/actions", json={"action": "cancel"})
    assert done.json()["card"]["status"] == "cancelled"


async def test_intake_route(client, ledger):
    await _seed(ledger)
    resp = client.post("/api/desk/projects/atlas/manager/intake", json={})
    assert resp.status_code == 200 and resp.json()["manager"] == "Ledger"
    assert uuid.UUID(resp.json()["job_id"])
    again = client.post("/api/desk/projects/atlas/manager/intake", json={})
    assert again.status_code == 400 and "already working" in again.json()["detail"]


async def test_a_post_that_is_not_json_is_refused(client, ledger):
    # Review finding m1: a page on another site can make the browser send a
    # plain form POST with the cached dashboard login, but not a JSON one
    # (that needs a preflight this server does not answer). Every Desk POST
    # therefore requires JSON — including the one that takes no fields.
    card, request = await _seed(ledger)
    for path in ("/api/desk/projects/atlas/manager/intake",
                 "/api/desk/projects/atlas/manager/resort",
                 "/api/desk/projects/atlas/messages",
                 f"/api/desk/items/{card.id}/actions"):
        bare = client.post(path)
        form = client.post(path, data={"body": "x", "action": "done"})
        text = client.post(path, content=b'{"body":"x","action":"done"}',
                           headers={"Content-Type": "text/plain"})
        for resp in (bare, form, text):
            assert resp.status_code == 415, (path, resp.status_code)
            assert resp.json()["detail"] == "Send JSON."
    assert ledger.jobs == [] and ledger.messages == [] and card.status == "open"


async def test_project_view_says_when_git_history_could_not_be_refreshed(client, ledger):
    await _seed(ledger)
    await ledger.log_event("atlas", "tick", "collector_problem",
                           data={"repo": "atlas", "problem": "git fetch failed: no route"})
    await ledger.log_event("pickem", "tick", "collector_problem",
                           data={"repo": "pickem", "problem": "x"})
    problems = client.get("/api/desk/projects/atlas").json()["activity"]["problems"]
    assert len(problems) == 1
    assert problems[0]["repo"] == "atlas"
    assert problems[0]["problem"] == "git fetch failed: no route" and problems[0]["age"]


# ── the app's files ─────────────────────────────────────────────────────────

@pytest.fixture
def app_files(tmp_path, monkeypatch):
    """A stand-in app directory, so the file route is tested on its own."""
    root = tmp_path / "server"
    app = root / "desk_app"
    (app / "views").mkdir(parents=True)
    (app / "index.html").write_text("<!doctype html><title>Desk</title>")
    (app / "app.js").write_text("export const x = 1;")
    (app / "styles.css").write_text("body{}")
    (app / "views" / "home.js").write_text("export const y = 2;")
    (app / "app.py").write_text("print('no')")
    (app / ".hidden.js").write_text("no")
    (root / ".env").write_text("WEB_AUTH_TOKEN=nope")
    (root / "desk.yml").write_text("desks: {}")
    monkeypatch.setattr(settings, "server_root", root)
    return app


def test_static_route_refuses_traversal(client, app_files):
    for path in ("/desk/%2e%2e/.env", "/desk/%2e%2e/%2e%2e/.env", "/desk/..%2f.env",
                 "/desk/app.py", "/desk/.hidden.js", "/desk/views/%2e%2e/%2e%2e/desk.yml",
                 "/desk/nope.js", "/desk/views"):
        assert client.get(path).status_code == 404, path
    ok = client.get("/desk/app.js")
    assert ok.status_code == 200 and "javascript" in ok.headers["content-type"]
    assert ok.headers["cache-control"] == "no-cache"
    assert client.get("/desk/styles.css").headers["content-type"].startswith("text/css")
    shell = client.get("/desk")
    assert shell.status_code == 200 and "text/html" in shell.headers["content-type"]
    assert client.get("/desk/").status_code == 200
    assert client.get("/desk/views/home.js").status_code == 200


def test_safe_app_path(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "server_root", tmp_path)
    app = tmp_path / "desk_app"
    (app / "views").mkdir(parents=True)
    (app / "app.js").write_text("x")
    (app / "views" / "home.js").write_text("x")
    (tmp_path / "secret.js").write_text("x")
    assert desk_api.safe_app_path("app.js") == app / "app.js"
    assert desk_api.safe_app_path("views/home.js") == app / "views" / "home.js"
    for bad in ("../secret.js", "views/../../secret.js", "/etc/passwd", "app.js\x00.png",
                "views\\home.js", "", ".git/config", "app.exe", "missing.js"):
        assert desk_api.safe_app_path(bad) is None, bad
    link = app / "link.js"
    link.symlink_to(tmp_path / "secret.js")
    assert desk_api.safe_app_path("link.js") is None            # resolves outside the app dir


def test_root_redirects_to_desk(client):
    resp = client.get("/")
    assert resp.status_code == 307 and resp.headers["location"] == "/desk"


def test_classic_serves_old_dashboard(client):
    resp = client.get("/classic")
    assert resp.status_code == 200 and "<th>Provider</th>" in resp.text


# ── phase 2: the owner's Approve ────────────────────────────────────────────


async def test_approve_is_an_owner_route_and_only_for_cards_that_carry_one(
        client, ledger, monkeypatch):
    await _seed(ledger)
    monkeypatch.setattr(settings, "desk_request_pause_usd", 25.0)
    request = await ledger.create_item("atlas", "request", {
        "title": "A chart", "status": "needs_owner"}, created_by="owner")
    spend = await ledger.create_item("atlas", "owner_action", {
        "title": "This request has cost $26", "source_ref": f"desk:spend:{request.id}",
        "parent_id": request.id}, created_by="tick")
    plain = await ledger.create_item("atlas", "owner_action", {
        "title": "Rotate the keys", "source_ref": "ctx:40"}, created_by="pm:Ledger")
    res = client.post(f"/api/desk/items/{spend.id}/actions", json={"action": "approve"})
    assert res.status_code == 200 and res.json()["card"]["status"] == "approved"
    assert request.status == "working"
    res = client.post(f"/api/desk/items/{plain.id}/actions", json={"action": "approve"})
    assert res.status_code == 400 and "nothing to approve" in res.json()["detail"]
    # the cross-site guard and the kill switch apply to it like any Desk write
    res = client.post(f"/api/desk/items/{plain.id}/actions", data={"action": "approve"})
    assert res.status_code == 415
    monkeypatch.setattr(settings, "desk_enabled", False)
    res = client.post(f"/api/desk/items/{plain.id}/actions", json={"action": "approve"})
    assert res.status_code == 409


async def test_a_request_card_shows_its_orders_and_what_it_has_cost(client, ledger, monkeypatch):
    monkeypatch.setattr(settings, "desk_request_pause_usd", 25.0)
    _, request = await _seed(ledger)
    worker = ledger.add_job(kind="pm-worker", status="completed", cost_usd_list=6.5,
                            payload={"desk": {"role": "worker", "desk_id": "atlas"}})
    order = await ledger.create_order("atlas", request.id, dict(
        kind="pm-worker", title="Add the chart", brief="b" * 90, status="evaluating",
        job_id=worker.id, job_ids=[{"job": str(worker.id), "role": "worker", "round": 1}]))
    await ledger.add_commits([{
        "desk_id": "atlas", "repo": "atlas", "sha": "c" * 40, "author": "w",
        "subject": "Add the chart", "body": f"x\n\nDesk-Order: {order.id}",
        "committed_at": datetime.now(timezone.utc), "job_id": None}])
    body = client.get(f"/api/desk/items/{request.id}").json()
    (shown,) = body["orders"]
    assert shown["title"] == "Add the chart" and shown["sequence"] == 1
    assert shown["jobs"][0]["id"] == str(worker.id) and shown["commits"][0]["sha"] == "c" * 10
    assert body["spend"] == {"usd_list": 6.5, "limit_usd": 25.0}
    assert client.get("/api/desk/fleet").json()["work"] == {"week_usd": 6.5}
    # a card that is not a request has no orders to show
    card, _ = await _seed_card_only(ledger)
    other = client.get(f"/api/desk/items/{card.id}").json()
    assert other["orders"] == [] and other["spend"] is None


async def _seed_card_only(ledger):
    card = await ledger.create_item("atlas", "owner_action", dict(OWNER_ACTION, source_ref="x:1"),
                                    created_by="pm")
    return card, None


async def test_delivery_feedback_route(client, ledger):
    await _seed(ledger)
    request = await ledger.create_item("atlas", "request", {
        "title": "A chart", "status": "delivered"}, created_by="owner")
    delivery, _ = await ledger.add_delivery("atlas", {
        "what": "Chart added", "why": "asked", "why_source": "owner", "source": "request",
        "item_id": request.id, "delivered_at": datetime.now(timezone.utc)})
    url = f"/api/desk/deliveries/{delivery.id}/feedback"
    assert client.post(url, json={"value": 2}).status_code == 400
    assert client.post(url, data={"value": "1"}).status_code == 415
    assert client.post(f"/api/desk/deliveries/{uuid.uuid4()}/feedback",
                       json={"value": 1}).status_code == 404
    assert client.post("/api/desk/deliveries/not-an-id/feedback",
                       json={"value": 1}).status_code == 404
    up = client.post(url, json={"value": 1})
    assert up.status_code == 200 and up.json()["delivery"]["feedback"] == 1
    assert request.status == "closed"
    down = client.post(url, json={"value": -1, "note": "It shows the wrong week"})
    assert down.status_code == 200 and down.json()["delivery"]["feedback"] == -1
    assert down.json()["delivery"]["feedback_note"] == "It shows the wrong week"
    assert request.status == "working"                     # reopened for the manager
    said = [m.body for m in ledger.messages if m.author == "owner"]
    assert said[-1] == "Not right: Chart added — It shows the wrong week"
    assert "evaluator_miss" in ledger.event_names("atlas")


# ── suggestion cards (plan 2026-12-04, task A4) ─────────────────────────────


async def test_suggestions_reach_the_home_and_project_pages_and_can_be_answered(client, ledger):
    await _seed(ledger)
    card = await ledger.create_item("atlas", "proposal", {
        "title": "Redeploy Atlas", "why": "October's code is live.",
        "plan": ["Open one deploy order"], "effort": "one deploy"}, created_by="pm:Ledger")
    other = await ledger.create_item("atlas", "proposal", {
        "title": "Add the missing check", "why": "Nothing notices.",
        "plan": ["One small order"], "effort": "one order"}, created_by="pm:Ledger")
    home = client.get("/api/desk/home").json()
    assert {s["title"] for s in home["suggests"]} == {"Redeploy Atlas", "Add the missing check"}
    assert home["suggests"][0]["manager"] == "Ledger"
    project = client.get("/api/desk/projects/atlas").json()
    assert {s["title"] for s in project["suggests"]} == {"Redeploy Atlas", "Add the missing check"}

    ok = client.post(f"/api/desk/items/{card.id}/actions", json={"action": "approve"})
    assert ok.status_code == 200 and card.status == "approved"
    again = client.post(f"/api/desk/items/{card.id}/actions", json={"action": "approve"})
    assert again.status_code == 400 and "already approved" in again.json()["detail"]
    no = client.post(f"/api/desk/items/{other.id}/actions",
                     json={"action": "dismiss", "answer": "Not this month."})
    assert no.status_code == 200 and other.status == "dismissed"
    assert other.answer == "Not this month."
    assert client.get("/api/desk/home").json()["suggests"] == []
    chat = client.get("/api/desk/projects/atlas").json()["messages"]
    assert "Approved suggestion: Redeploy Atlas" in [m["body"] for m in chat]


async def test_resort_route(client, ledger):
    await _seed(ledger)
    ok = client.post("/api/desk/projects/atlas/manager/resort", json={})
    assert ok.status_code == 200 and ok.json()["manager"] == "Ledger" and ok.json()["job_id"]
    busy = client.post("/api/desk/projects/atlas/manager/resort", json={})
    assert busy.status_code == 400 and "already working" in busy.json()["detail"]
    assert client.post("/api/desk/projects/nope/manager/resort", json={}).status_code == 404


async def test_approving_a_suggestion_says_whether_the_manager_is_on_it(client, ledger):
    # The reviewer's M2: a paused manager was reported as "on it".
    await _seed(ledger)
    fields = {"why": "w", "plan": ["one order"], "effort": "small"}
    first = await ledger.create_item("atlas", "proposal", {**fields, "title": "First"},
                                     created_by="pm:Ledger")
    awake = client.post(f"/api/desk/items/{first.id}/actions", json={"action": "approve"}).json()
    assert awake["manager"] == {"manager": "Ledger", "woken": True, "why_not": None}
    for job in ledger.jobs:
        job.status = "completed"
    manager = await ledger.current_manager("atlas")
    manager.status = "paused"
    second = await ledger.create_item("atlas", "proposal", {**fields, "title": "Second"},
                                      created_by="pm:Ledger")
    asleep = client.post(f"/api/desk/items/{second.id}/actions", json={"action": "approve"})
    assert asleep.status_code == 200 and second.status == "approved"
    assert asleep.json()["manager"] == {"manager": "Ledger", "woken": False, "why_not": "paused"}
