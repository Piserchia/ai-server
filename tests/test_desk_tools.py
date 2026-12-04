"""The project manager's tools: what a PM session may read and write."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.desk import rules, tools
from src.desk.config import load_desks
from src.desk.tools import ToolContext, ToolRefused
from tests.desk_fakes import FakeStore

REPO = Path(__file__).resolve().parent.parent
DESKS = load_desks(REPO / "desk.yml")
OWNER_ACTION = {"kind": "owner_action", "title": "Rotate the keys", "why": "they leaked",
                "unblocks": "the next deploy", "steps": ["Open the vendor console", "Rotate"],
                "effort": "5 min", "source_ref": ".context/CONTEXT.md:40"}


@pytest.fixture
async def ledger(monkeypatch):
    fake = FakeStore()
    monkeypatch.setattr(tools, "store", fake)
    monkeypatch.setattr(tools, "load_desks", lambda: DESKS)
    monkeypatch.setattr(tools.audit_log, "append", lambda *a, **k: None)
    # Pinned, not read from the environment: the deploy gate runs with
    # production's .env, where the owner may have changed either.
    monkeypatch.setattr(tools.settings, "desk_enabled", True)
    monkeypatch.setattr(tools.settings, "desk_weekly_budget_usd", 40.0)
    monkeypatch.setattr(tools.settings, "desk_orders_enabled", True)
    monkeypatch.setattr(tools.settings, "desk_orders_per_request", 6)
    monkeypatch.setattr(tools.settings, "desk_worker_jobs_per_day", 8)
    monkeypatch.setattr(tools.settings, "desk_owner_wakes_per_day", 30)
    monkeypatch.setattr(tools.settings, "desk_request_pause_usd", 25.0)
    monkeypatch.setattr(tools.settings, "desk_worker_session_s", 4500)
    monkeypatch.setattr(tools.settings, "desk_workers_at_once", 4)
    monkeypatch.setattr(tools.settings, "router_providers_enabled", "anthropic")
    monkeypatch.setattr(tools.actions, "store", fake)
    monkeypatch.setattr(tools.actions, "load_desks", lambda: DESKS)
    fake.cancelled_jobs = []

    async def cancel_job_durable(job, *, stage):
        fake.cancelled_jobs.append((job.id, stage))
        job.status = "cancelled"
        return "cancelled_queued"

    monkeypatch.setattr(tools.actions, "cancel_job_durable", cancel_job_durable)
    fake.ledger = await fake.hire_manager("atlas", "Ledger", "Dry. Numbers first.")
    fake.gus = await fake.hire_manager("pickem", "Gus", "Brief.")
    return fake


def _ctx(fake, desk_id="atlas", role="pm", mode="respond") -> ToolContext:
    manager = fake.ledger if desk_id == "atlas" else fake.gus
    return ToolContext(desk_id=desk_id, role=role, mode=mode, job_id=str(uuid.uuid4()),
                       manager_id=str(manager.id), manager_name=manager.name)


def _job(payload, created_by="desk") -> SimpleNamespace:
    return SimpleNamespace(id=uuid.uuid4(), payload=payload, created_by=created_by)


PM_PAYLOAD = {"desk": {"role": "pm", "desk_id": "atlas", "mode": "respond"}}


# ── context ─────────────────────────────────────────────────────────────────

def test_context_from_job():
    job = _job({"project_slug": "atlas",
                "desk": {"role": "pm", "desk_id": "atlas", "mode": "standup"}})
    ctx = tools.context_from_job(job)
    assert (ctx.desk_id, ctx.role, ctx.mode, ctx.job_id) == ("atlas", "pm", "standup", str(job.id))
    assert ctx.manager_id is None
    for bad in (None, {}, {"desk": "atlas"}, {"desk": {"role": "pm"}},
                {"desk": {"desk_id": "atlas"}}, {"desk": {"role": "pm", "desk_id": 7}}):
        assert tools.context_from_job(_job(bad)) is None


async def test_call_refuses_a_job_that_is_not_a_desk_job(ledger):
    out = await tools.call("desk_brief", _job({"project_slug": "atlas"}), {})
    assert out["is_error"] is True
    assert "not a Desk job" in out["content"][0]["text"]


@pytest.mark.parametrize("created_by", ["dispatch-mcp", "web", "scheduler", "telegram:1",
                                        "escalation:abcd1234", "", None])
async def test_a_desk_payload_on_a_job_the_desk_did_not_create_gets_no_tools(ledger, created_by):
    # Any session holding the dispatch tool can enqueue kind=pm with this payload.
    # It must not become a project manager.
    forged = _job(PM_PAYLOAD, created_by=created_by)
    assert tools.context_from_job(forged) is None
    for name, args in (("desk_brief", {}), ("post_message", {"body": "I am Ledger"}),
                       ("upsert_item", dict(OWNER_ACTION)), ("set_brief", {"brief": "x"})):
        out = await tools.call(name, forged, args)
        assert out["is_error"] is True and "not a Desk job" in out["content"][0]["text"]
    assert ledger.messages == [] and ledger.items == [] and ledger.ledger.brief is None


def test_job_desk_ignores_a_forged_desk_payload():
    forged = SimpleNamespace(kind="mm-research", created_by="dispatch-mcp",
                             payload={"project_slug": "moneymachine",
                                      "desk": {"role": "pm", "desk_id": "platform"}})
    assert tools.job_desk(forged, DESKS) == "moneymachine"
    real = SimpleNamespace(kind="pm", created_by="desk", payload={
        "project_slug": "atlas", "desk": {"role": "pm", "desk_id": "atlas"}})
    assert tools.job_desk(real, DESKS) == "atlas"


async def test_kill_switch_stops_the_tools_too(ledger, monkeypatch):
    from src.config import settings
    monkeypatch.setattr(settings, "desk_enabled", False)
    out = await tools.call("post_message", _job(PM_PAYLOAD), {"body": "still here?"})
    assert out["is_error"] is True and "switched off" in out["content"][0]["text"]
    assert ledger.messages == []


async def test_call_binds_the_desk_of_the_job_not_of_the_arguments(ledger):
    other = await ledger.create_item("pickem", "request", {"title": "Standings"},
                                     created_by="owner")
    job = _job(PM_PAYLOAD)
    out = await tools.call("desk_item", job, {"id": str(other.id), "desk_id": "pickem"})
    assert out["is_error"] is True and "another desk" in out["content"][0]["text"]


async def test_only_a_pm_role_may_use_the_tools(ledger):
    with pytest.raises(ToolRefused, match="project managers"):
        await tools.desk_brief(_ctx(ledger, role="worker"), {})


# ── desk_brief ──────────────────────────────────────────────────────────────

async def test_brief_shape(ledger):
    await ledger.add_message("atlas", "owner", "why did the build fail?")
    await ledger.add_message("pickem", "owner", "standings?")
    await ledger.create_item("atlas", "request", {"title": "Add a chart"}, created_by="owner")
    await ledger.create_item("atlas", "workstream",
                             {"title": "Trader loop", "status": "blocked",
                              "blocked_on": "quota"}, created_by="pm")
    await ledger.create_item("atlas", "owner_action",
                             {k: v for k, v in OWNER_ACTION.items() if k != "kind"},
                             created_by="pm")
    brief = await tools.desk_brief(_ctx(ledger, mode="standup"), {})
    assert set(brief) == {"you", "today", "desk", "brief", "unanswered", "needs_you",
                          "working", "blocked", "recent_deliveries", "lessons", "suggestions",
                          "orders_enabled", "order_kinds", "orders", "triggers", "budget"}
    assert brief["you"] == {"name": "Ledger", "voice": "Dry. Numbers first.", "generation": 1,
                            "desk": "Atlas", "mode": "standup"}
    assert brief["desk"]["projects"] == ["atlas"] and brief["desk"]["primary"] == "atlas"
    assert "CHANGELOG.md" in brief["desk"]["sources"]
    assert [m["body"] for m in brief["unanswered"]] == ["why did the build fail?"]
    assert [c["title"] for c in brief["working"]] == ["Add a chart"]
    assert [c["title"] for c in brief["blocked"]] == ["Trader loop"]
    assert [c["title"] for c in brief["needs_you"]] == ["Rotate the keys"]
    assert brief["lessons"] == [] and brief["orders_enabled"] is True
    assert brief["orders"] == [] and brief["triggers"] == []
    assert brief["budget"] == {"week_overhead_usd": 0.0, "limit_usd": 40.0,
                               "worker_jobs_today": 0, "worker_jobs_cap": 8}


async def test_brief_names_where_each_repo_is(ledger, monkeypatch, tmp_path):
    monkeypatch.setattr(tools, "pick_repo_path", lambda repo: tmp_path / repo.name)
    brief = await tools.desk_brief(_ctx(ledger), {})
    assert brief["desk"]["repos"] == [{"name": "atlas", "path": str(tmp_path / "atlas")}]
    monkeypatch.setattr(tools, "pick_repo_path", lambda repo: None)
    brief = await tools.desk_brief(_ctx(ledger), {})
    assert brief["desk"]["repos"] == [{"name": "atlas", "path": None}]


async def test_brief_stays_small_and_says_what_it_left_out(ledger):
    for n in range(300):
        await ledger.create_item("atlas", "workstream",
                                 {"title": f"Workstream {n} " + "x" * 150}, created_by="pm")
    text = tools.render(await tools.desk_brief(_ctx(ledger), {}))
    assert len(text) <= 24_000
    data = json.loads(text)
    assert len(data["working"]) < 300
    assert data["working_omitted"] == 300 - len(data["working"])


def test_render_passes_small_results_through():
    assert json.loads(tools.render({"a": 1, "when": datetime(2026, 12, 2, tzinfo=timezone.utc)}))[
        "when"] == "2026-12-02T00:00:00+00:00"



async def _commit(ledger, sha, days_ago, desk_id="atlas"):
    when = datetime.now(timezone.utc) - timedelta(days=days_ago)
    await ledger.add_commits([{"desk_id": desk_id, "repo": desk_id, "sha": sha,
                               "author": "a", "subject": "s", "body": None,
                               "committed_at": when, "job_id": None}])
    return when


async def test_a_delivery_takes_its_date_from_the_commit_it_names(ledger):
    # Found live 2026-12-03: a first briefing recorded ten deliveries from the
    # last month and every one was stamped "today".
    ctx = _ctx(ledger)
    shipped = await _commit(ledger, "abc1234" + "0" * 33, days_ago=12)
    await tools.record_delivery(ctx, {"what": "Chart", "why": "asked", "why_source": "commit",
                                      "source": "session", "dedupe_key": "abc1234"})
    assert ledger.deliveries[-1].delivered_at == shipped
    # ... or from the evidence, the newest of the commits it lists
    older = await _commit(ledger, "def5678" + "1" * 33, days_ago=20)
    newer = await _commit(ledger, "fed9876" + "2" * 33, days_ago=3)
    await tools.record_delivery(ctx, {
        "what": "Table", "why": "asked", "why_source": "commit", "source": "loop",
        "dedupe_key": "weekly-rollup-7",
        "evidence": {"commits": ["def5678", "fed9876" + "2" * 33]}})
    assert ledger.deliveries[-1].delivered_at == newer and older < newer


async def test_a_stated_delivery_date_wins_over_the_commit(ledger):
    ctx = _ctx(ledger)
    await _commit(ledger, "abc1234" + "0" * 33, days_ago=12)
    await tools.record_delivery(ctx, {
        "what": "Chart", "why": "asked", "why_source": "commit", "source": "session",
        "dedupe_key": "abc1234", "delivered_at": "2026-11-20T15:00:00Z"})
    assert ledger.deliveries[-1].delivered_at == datetime(2026, 11, 20, 15, 0,
                                                          tzinfo=timezone.utc)


async def test_a_delivery_with_no_date_and_no_known_commit_is_refused(ledger):
    ctx = _ctx(ledger)
    await _commit(ledger, "abc1234" + "0" * 33, days_ago=12, desk_id="pickem")  # another desk's
    for key in ("trader-T-0054", "abc1234", "abc", ""):
        with pytest.raises(ToolRefused, match="when it shipped"):
            await tools.record_delivery(ctx, {
                "what": "Governor graded the week", "why": "x", "why_source": "CHANGELOG",
                "source": "loop", "dedupe_key": key})
    assert ledger.deliveries == []


async def test_a_request_delivered_now_needs_no_date(ledger):
    ctx = _ctx(ledger)
    request = await ledger.create_item("atlas", "request", {"title": "Add a chart"},
                                       created_by="owner")
    before = datetime.now(timezone.utc)
    await tools.record_delivery(ctx, {"what": "Chart added", "why": "the owner asked",
                                      "why_source": "owner message", "source": "request",
                                      "item_id": str(request.id)})
    assert before <= ledger.deliveries[-1].delivered_at <= datetime.now(timezone.utc)


async def test_only_an_open_request_may_be_delivered_without_a_date(ledger):
    # Linking a loop result to the workstream card it belongs to must not
    # bring the silent "today" back.
    ctx = _ctx(ledger)
    stream = await ledger.create_item("atlas", "workstream", {"title": "Trader paper book"},
                                      created_by="pm:Ledger")
    action = await ledger.create_item("atlas", "owner_action", {"title": "Renew"},
                                      created_by="pm:Ledger")
    closed = await ledger.create_item("atlas", "request", {"title": "Old", "status": "closed"},
                                      created_by="owner")
    for card in (stream, action, closed):
        with pytest.raises(ToolRefused, match="when it shipped"):
            await tools.record_delivery(ctx, {
                "what": "Governor graded the week", "why": "x", "why_source": "CHANGELOG",
                "source": "loop", "item_id": str(card.id)})
    assert ledger.deliveries == []
    # ... but with a date it may still be linked to that card
    await tools.record_delivery(ctx, {
        "what": "Governor graded the week", "why": "x", "why_source": "CHANGELOG",
        "source": "loop", "item_id": str(stream.id), "delivered_at": "2026-11-22"})
    assert ledger.deliveries[-1].item_id == stream.id


async def test_a_collected_commit_dates_a_request_delivery_too(ledger):
    ctx = _ctx(ledger)
    shipped = await _commit(ledger, "abc1234" + "0" * 33, days_ago=4)
    request = await ledger.create_item("atlas", "request", {"title": "Add a chart"},
                                       created_by="owner")
    await tools.record_delivery(ctx, {"what": "Chart added", "why": "the owner asked",
                                      "why_source": "owner message", "source": "request",
                                      "item_id": str(request.id), "dedupe_key": "abc1234"})
    assert ledger.deliveries[-1].delivered_at == shipped and request.status == "delivered"


async def test_a_delivery_is_never_dated_in_the_future(ledger):
    ctx = _ctx(ledger)
    await _commit(ledger, "abc1234" + "0" * 33, days_ago=-3)          # a clock that ran ahead
    for extra in ({"delivered_at": "2099-01-01T00:00:00Z", "dedupe_key": "k1"},
                  {"dedupe_key": "abc1234"}):
        await tools.record_delivery(ctx, {"what": "Chart", "why": "asked",
                                          "why_source": "commit", "source": "session", **extra})
        assert ledger.deliveries[-1].delivered_at <= datetime.now(timezone.utc)


async def test_the_date_is_the_newest_of_all_the_commits_a_delivery_names(ledger):
    ctx = _ctx(ledger)
    await _commit(ledger, "abc1234" + "0" * 33, days_ago=20)
    shas = []
    for n in range(15):                                               # oldest first
        sha = f"{n:07x}".replace("0", "d") + "3" * 33
        shas.append(sha)
        await _commit(ledger, sha, days_ago=19 - n)
    newest = max(c.committed_at for c in ledger.commits)
    await tools.record_delivery(ctx, {
        "what": "Fifteen commits", "why": "asked", "why_source": "commit", "source": "loop",
        "dedupe_key": "abc1234", "evidence": {"commits": shas}})
    assert ledger.deliveries[-1].delivered_at == newest


async def test_a_date_without_a_time_is_the_middle_of_that_day(ledger):
    # Found live 2026-12-03: a manager passed "2026-12-03"; stored as midnight
    # UTC it read as the evening of 12-02 where the owner lives.
    ctx = _ctx(ledger)
    await tools.record_delivery(ctx, {"what": "Chart", "why": "asked", "why_source": "commit",
                                      "source": "session", "dedupe_key": "k1",
                                      "delivered_at": "2026-11-22"})
    assert ledger.deliveries[-1].delivered_at == datetime(2026, 11, 22, 12, 0,
                                                          tzinfo=timezone.utc)
    # ... unless the commit it names was made that day: then the commit's own time
    shipped = datetime(2026, 11, 20, 21, 30, tzinfo=timezone.utc)
    await ledger.add_commits([{"desk_id": "atlas", "repo": "atlas", "sha": "abc1234" + "0" * 33,
                               "author": "a", "subject": "s", "body": None,
                               "committed_at": shipped, "job_id": None}])
    for stated in ("2026-11-20", "2026-11-21"):       # the commit's day in UTC, or the day after
        await tools.record_delivery(ctx, {
            "what": "Table", "why": "asked", "why_source": "commit", "source": "session",
            "dedupe_key": "abc1234", "delivered_at": stated, "evidence": {"url": stated}})
        ledger.deliveries[-1].dedupe_key = stated          # let the next call record again
        assert ledger.deliveries[-1].delivered_at == shipped
    await tools.record_delivery(ctx, {
        "what": "Later", "why": "asked", "why_source": "commit", "source": "session",
        "dedupe_key": "abc1234", "delivered_at": "2026-11-25"})   # deployed days after the commit
    assert ledger.deliveries[-1].delivered_at == datetime(2026, 11, 25, 12, 0,
                                                          tzinfo=timezone.utc)
    # a commit made late in the evening is already "tomorrow" in UTC
    late = datetime(2026, 11, 21, 2, 0, tzinfo=timezone.utc)      # 21:00 on 11-20 in New York
    await ledger.add_commits([{"desk_id": "atlas", "repo": "atlas", "sha": "fed4321" + "0" * 33,
                               "author": "a", "subject": "s", "body": None,
                               "committed_at": late, "job_id": None}])
    await tools.record_delivery(ctx, {
        "what": "Evening", "why": "asked", "why_source": "commit", "source": "session",
        "dedupe_key": "fed4321", "delivered_at": "2026-11-20"})
    assert ledger.deliveries[-1].delivered_at == late
    # a full timestamp is taken as written, whatever commit is named
    await tools.record_delivery(ctx, {
        "what": "Exact", "why": "asked", "why_source": "commit", "source": "session",
        "dedupe_key": "k-exact", "evidence": {"commits": ["abc1234"]},
        "delivered_at": "2026-11-25T00:00:00Z"})
    assert ledger.deliveries[-1].what == "Exact"
    assert ledger.deliveries[-1].delivered_at == datetime(2026, 11, 25, 0, 0,
                                                          tzinfo=timezone.utc)

# ── reads ───────────────────────────────────────────────────────────────────

async def test_tools_refuse_cross_desk_item(ledger):
    other = await ledger.create_item("pickem", "request", {"title": "Standings"},
                                     created_by="owner")
    ctx = _ctx(ledger)
    for fn, args in ((tools.desk_item, {"id": str(other.id)}),
                     (tools.update_item, {"id": str(other.id), "title": "mine now"}),
                     (tools.record_delivery, {"what": "w", "why": "y", "why_source": "z",
                                              "source": "session", "item_id": str(other.id)})):
        with pytest.raises(ToolRefused, match="another desk"):
            await fn(ctx, args)
    assert other.title == "Standings" and ledger.deliveries == []
    with pytest.raises(ToolRefused, match="not a valid id"):
        await tools.desk_item(ctx, {"id": "12345"})
    with pytest.raises(ToolRefused, match="no card with that id"):
        await tools.desk_item(ctx, {"id": str(uuid.uuid4())})


async def test_desk_commits_and_jobs_are_scoped_and_bounded(ledger):
    now = datetime.now(timezone.utc)
    await ledger.add_commits([
        dict(desk_id="atlas", repo="atlas", sha="a" * 40, author="A", subject="one",
             body="b" * 5000, committed_at=now - timedelta(days=1), job_id=None, order_id=None),
        dict(desk_id="pickem", repo="pickem", sha="b" * 40, author="A", subject="other",
             body=None, committed_at=now, job_id=None, order_id=None)])
    commits = await tools.desk_commits(_ctx(ledger), {"since_days": 999, "limit": 999})
    assert [c["subject"] for c in commits["commits"]] == ["one"]
    assert len(commits["commits"][0]["body"]) <= 600 and commits["since_days"] == 45
    ledger.add_job(kind="atlas-build", payload={"project_slug": "atlas"}, status="failed",
                   error_message="boom")
    ledger.add_job(kind="pickem-sync", payload=None)
    ledger.add_job(kind="server-upkeep", payload=None)
    jobs = await tools.desk_jobs(_ctx(ledger), {})
    assert [j["kind"] for j in jobs["jobs"]] == ["atlas-build"]
    assert jobs["jobs"][0]["error"] == "boom"


# ── writes ──────────────────────────────────────────────────────────────────

async def test_tools_clip_and_validate(ledger):
    ctx = _ctx(ledger)
    made = await tools.upsert_item(ctx, {"kind": "workstream", "title": "T" * 201,
                                         "plan": ["  step one  ", "s" * 500]})
    item = ledger.items[-1]
    assert made["created"] is True and len(item.title) == 200 and item.title.endswith("…")
    assert item.plan == ["step one", "s" * 500] and item.source == "pm"
    assert item.created_by == "pm:Ledger"
    # a list entry is never cut: a step can be a command the owner copies
    with pytest.raises(ToolRefused, match="steps entry 1 is 501 characters"):
        await tools.upsert_item(ctx, {**OWNER_ACTION, "steps": ["`" + "x" * 499 + "`"],
                                      "source_ref": "other:1"})
    with pytest.raises(ToolRefused, match="an owner action must say why it matters"):
        await tools.upsert_item(ctx, {"kind": "owner_action", "title": "Rotate keys"})
    with pytest.raises(ToolRefused, match="status `shipping` is not allowed"):
        await tools.upsert_item(ctx, {"kind": "workstream", "title": "x", "status": "shipping"})
    with pytest.raises(ToolRefused, match="why it matters"):          # a suggestion needs more
        await tools.upsert_item(ctx, {"kind": "proposal", "title": "x"})
    assert len(ledger.items) == 1


async def test_upsert_owner_action_is_idempotent_on_source(ledger):
    ctx = _ctx(ledger)
    first = await tools.upsert_item(ctx, dict(OWNER_ACTION))
    again = await tools.upsert_item(ctx, {**OWNER_ACTION, "title": "Rotate the API keys"})
    assert first["created"] is True and again["created"] is False
    assert first["id"] == again["id"] and len(ledger.items) == 1
    assert ledger.items[0].title == "Rotate the API keys"


# ── upsert must not be a way around the card rules (review finding I1) ───────

async def test_upsert_cannot_close_an_owner_action_without_evidence(ledger):
    ctx = _ctx(ledger)
    await tools.upsert_item(ctx, dict(OWNER_ACTION))
    with pytest.raises(ToolRefused, match="evidence"):
        await tools.upsert_item(ctx, {**OWNER_ACTION, "status": "done"})
    assert ledger.items[0].status == "open"
    out = await tools.upsert_item(ctx, {**OWNER_ACTION, "status": "done",
                                        "evidence": "keys rotated in commit abc1234"})
    assert out["created"] is False and ledger.items[0].status == "done"
    assert ledger.events[-1].data["evidence"] == "keys rotated in commit abc1234"


async def test_upsert_refuses_to_change_a_card_of_another_kind(ledger):
    ctx = _ctx(ledger)
    await tools.upsert_item(ctx, dict(OWNER_ACTION))
    with pytest.raises(ToolRefused, match="already an owner action"):
        await tools.upsert_item(ctx, {"kind": "workstream", "title": "Key rotation",
                                      "status": "closed",
                                      "source_ref": OWNER_ACTION["source_ref"]})
    card = ledger.items[0]
    assert (card.kind, card.status, card.title) == ("owner_action", "open", "Rotate the keys")
    assert len(ledger.items) == 1


async def test_upsert_says_when_it_replaced_a_card_and_what_it_was(ledger):
    ctx = _ctx(ledger)
    first = await tools.upsert_item(ctx, dict(OWNER_ACTION))
    assert first == {"id": first["id"], "created": True, "kind": "owner_action",
                     "status": "open"}
    second = await tools.upsert_item(ctx, {**OWNER_ACTION, "title": "Rotate the Alpaca keys"})
    assert second["created"] is False and second["id"] == first["id"]
    assert second["replaced_title"] == "Rotate the keys"
    assert "source_ref" in second["note"] and "unique" in second["note"]


async def test_the_owners_words_cannot_be_rewritten(ledger):
    ctx = _ctx(ledger)
    message = await ledger.add_message("atlas", "owner", "Add a drawdown chart")
    made = await tools.upsert_item(ctx, {"kind": "request", "title": "Drawdown chart",
                                         "from_message": str(message.id)})
    request = ledger.items[0]
    # through update_item
    with pytest.raises(ToolRefused, match="the owner's words"):
        await tools.update_item(ctx, {"id": made["id"], "body": "Add a pie chart"})
    # through a workstream upsert aimed at the request's source
    with pytest.raises(ToolRefused, match="already a request"):
        await tools.upsert_item(ctx, {"kind": "workstream", "title": "x", "body": "mine",
                                      "source_ref": f"message:{message.id}"})
    assert request.body == "Add a drawdown chart" and request.source == "owner"
    # a PM-written card's body is the PM's to change
    stream = await tools.upsert_item(ctx, {"kind": "workstream", "title": "w", "body": "v1"})
    await tools.update_item(ctx, {"id": stream["id"], "body": "v2"})
    assert ledger.items[-1].body == "v2"


async def test_request_from_message_copies_owner_words(ledger):
    ctx = _ctx(ledger)
    message = await ledger.add_message("atlas", "owner", "Please add a drawdown chart to /firm")
    made = await tools.upsert_item(ctx, {
        "kind": "request", "title": "Drawdown chart on /firm", "from_message": str(message.id),
        "acceptance": ["/firm shows a drawdown chart"], "plan": ["build", "deploy"],
        "status": "planned", "body": "the PM's paraphrase must not replace the owner's words"})
    item = ledger.items[-1]
    assert item.body == "Please add a drawdown chart to /firm"
    assert item.source == "owner" and item.status == "planned"
    assert item.source_ref == f"message:{message.id}"
    # recording the same message twice updates the one request
    again = await tools.upsert_item(ctx, {"kind": "request", "title": "Drawdown chart",
                                          "from_message": str(message.id)})
    assert again["id"] == made["id"] and len(ledger.items) == 1


async def test_a_note_about_a_card_cannot_become_a_request(ledger):
    # "Done: …", "Answer to …" and "Nudge: …" are written on the owner's behalf
    # when they click a card. They carry the card's id and are not asks.
    ctx = _ctx(ledger)
    card = await ledger.create_item("atlas", "owner_action",
                                    {k: v for k, v in OWNER_ACTION.items() if k != "kind"},
                                    created_by="pm")
    note = await ledger.add_message("atlas", "owner", "Done: Rotate the keys", item_id=card.id)
    with pytest.raises(ToolRefused, match="a note about a card"):
        await tools.upsert_item(ctx, {"kind": "request", "title": "Rotate the keys",
                                      "from_message": str(note.id)})
    assert [i.kind for i in ledger.items] == ["owner_action"]


async def test_pm_cannot_claim_owner_source(ledger):
    ctx = _ctx(ledger)
    with pytest.raises(ToolRefused, match="from_message"):
        await tools.upsert_item(ctx, {"kind": "request", "title": "My own idea"})
    pm_message = await ledger.add_message("atlas", "pm", "I think we should…")
    with pytest.raises(ToolRefused, match="not a message from the owner"):
        await tools.upsert_item(ctx, {"kind": "request", "title": "x",
                                      "from_message": str(pm_message.id)})
    other = await ledger.add_message("pickem", "owner", "standings?")
    with pytest.raises(ToolRefused, match="another desk"):
        await tools.upsert_item(ctx, {"kind": "request", "title": "x",
                                      "from_message": str(other.id)})
    made = await tools.upsert_item(ctx, {"kind": "workstream", "title": "w", "source": "owner",
                                         "answer": "yes", "check_note": "Delivered"})
    item = ledger.items[-1]
    assert made["created"] and item.source == "pm" and item.answer is None
    assert item.check_note is None


async def test_update_item_rules(ledger):
    ctx = _ctx(ledger)
    item = await ledger.create_item("atlas", "workstream", {"title": "Trader loop"},
                                    created_by="pm")
    before = item.as_of
    with pytest.raises(ToolRefused, match="blocked on"):
        await tools.update_item(ctx, {"id": str(item.id), "status": "blocked"})
    out = await tools.update_item(ctx, {"id": str(item.id), "status": "blocked",
                                        "blocked_on": "quota", "blocked_reason": "paused",
                                        "verified": True, "snoozed_until": "2030-01-01",
                                        "answer": "x"})
    assert out["status"] == "blocked" and item.blocked_on == "quota"
    assert item.as_of > before and item.snoozed_until is None and item.answer is None
    with pytest.raises(ToolRefused, match="not allowed for a workstream"):
        await tools.update_item(ctx, {"id": str(item.id), "status": "delivered"})
    with pytest.raises(ToolRefused, match="nothing to change"):
        await tools.update_item(ctx, {"id": str(item.id)})


async def test_closing_an_owner_action_needs_evidence(ledger):
    ctx = _ctx(ledger)
    card = await ledger.create_item(
        "atlas", "owner_action", {k: v for k, v in OWNER_ACTION.items() if k != "kind"},
        created_by="pm")
    with pytest.raises(ToolRefused, match="evidence"):
        await tools.update_item(ctx, {"id": str(card.id), "status": "done"})
    await tools.update_item(ctx, {"id": str(card.id), "status": "done",
                                  "evidence": "keys rotated in commit abc1234"})
    assert card.status == "done"
    event = ledger.events[-1]
    assert event.event == "update_item" and event.actor == "pm:Ledger"
    assert event.data["evidence"] == "keys rotated in commit abc1234"


async def test_post_message_marks_only_own_desk_answered(ledger):
    ctx = _ctx(ledger)
    mine = await ledger.add_message("atlas", "owner", "why?")
    theirs = await ledger.add_message("pickem", "owner", "standings?")
    with pytest.raises(ToolRefused, match="another desk"):
        await tools.post_message(ctx, {"body": "because", "reply_to": [str(mine.id),
                                                                       str(theirs.id)]})
    assert mine.answered_at is None and len(ledger.messages) == 2
    out = await tools.post_message(ctx, {"body": "Because the gate failed.",
                                         "reply_to": [str(mine.id)]})
    assert out["answered"] == 1 and mine.answered_at is not None
    assert theirs.answered_at is None
    posted = ledger.messages[-1]
    assert posted.author == "pm" and posted.manager_id == ledger.ledger.id
    assert str(posted.job_id) == ctx.job_id
    with pytest.raises(ToolRefused, match="empty"):
        await tools.post_message(ctx, {"body": "   "})


async def test_record_delivery_requires_why_source(ledger):
    ctx = _ctx(ledger)
    with pytest.raises(ToolRefused, match="why_source is required"):
        await tools.record_delivery(ctx, {"what": "Chart", "why": "asked", "source": "session"})
    out = await tools.record_delivery(ctx, {
        "what": "Chart", "why": "not recorded", "why_source": "not recorded",
        "source": "session", "dedupe_key": "a" * 40, "delivered_at": "2026-12-01T10:00:00Z",
        "evidence": {"commits": ["a" * 40], "checks": ["pytest green"], "url": "https://x/y",
                     "junk": {"nested": True}}})
    delivery = ledger.deliveries[-1]
    assert out["created"] is True
    assert delivery.delivered_at == datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    assert delivery.evidence == {"commits": ["a" * 40], "checks": ["pytest green"],
                                 "url": "https://x/y"}
    again = await tools.record_delivery(ctx, {
        "what": "Chart again", "why": "x", "why_source": "y", "source": "session",
        "dedupe_key": "a" * 40, "delivered_at": "2026-12-01T10:00:00Z"})
    assert again["created"] is False and len(ledger.deliveries) == 1
    with pytest.raises(ToolRefused, match="not a date"):
        await tools.record_delivery(ctx, {"what": "w", "why": "y", "why_source": "z",
                                          "source": "loop", "delivered_at": "last tuesday"})


async def test_record_delivery_marks_request_delivered(ledger):
    ctx = _ctx(ledger)
    request = await ledger.create_item("atlas", "request", {"title": "Add a chart"},
                                       created_by="owner")
    await tools.record_delivery(ctx, {"what": "Chart added", "why": "the owner asked",
                                      "why_source": "owner message", "source": "request",
                                      "item_id": str(request.id)})
    assert request.status == "delivered"
    assert ledger.deliveries[-1].item_id == request.id


async def test_set_brief(ledger):
    ctx = _ctx(ledger)
    await tools.set_brief(ctx, {"brief": "B" * 9000})
    assert len(ledger.ledger.brief) == 4000
    with pytest.raises(ToolRefused, match="empty"):
        await tools.set_brief(ctx, {"brief": ""})


async def test_every_write_is_logged_with_the_pm_as_actor(ledger):
    ctx = _ctx(ledger)
    await tools.upsert_item(ctx, {"kind": "workstream", "title": "w"})
    await tools.set_brief(ctx, {"brief": "b"})
    await tools.post_message(ctx, {"body": "hello"})
    assert [(e.event, e.actor) for e in ledger.events] == [
        ("upsert_item", "pm:Ledger"), ("set_brief", "pm:Ledger"), ("post_message", "pm:Ledger")]
    assert all(str(e.job_id) == ctx.job_id for e in ledger.events)


# ── the SDK-facing wrapper ──────────────────────────────────────────────────

async def test_ledger_unavailable_is_an_error_result(ledger):
    ledger.down = True
    job = _job({"desk": {"role": "pm", "desk_id": "atlas", "mode": "respond"}})
    out = await tools.call("desk_brief", job, {})
    assert out["is_error"] is True and "migration 009" in out["content"][0]["text"]


async def test_call_returns_text_content_and_audits(ledger, monkeypatch):
    seen = []
    monkeypatch.setattr(tools.audit_log, "append", lambda job_id, kind, **kw: seen.append(
        (job_id, kind, kw)))
    job = _job({"desk": {"role": "pm", "desk_id": "atlas", "mode": "respond"}})
    ok = await tools.call("set_brief", job, {"brief": "Atlas in one line."})
    assert "is_error" not in ok and ok["content"][0]["type"] == "text"
    bad = await tools.call("set_brief", job, {"brief": ""})
    assert bad["is_error"] is True
    assert [(k, kw["tool"], kw["ok"]) for _, k, kw in seen] == [
        ("desk_tool", "set_brief", True), ("desk_tool", "set_brief", False)]
    assert seen[0][0] == str(job.id)


async def test_call_contains_an_unexpected_error(ledger, monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("db exploded: password=hunter2")

    monkeypatch.setattr(ledger, "list_items", boom)
    job = _job({"desk": {"role": "pm", "desk_id": "atlas", "mode": "respond"}})
    out = await tools.call("desk_brief", job, {})
    assert out["is_error"] is True
    assert "hunter2" not in out["content"][0]["text"]


def test_tool_specs_are_well_formed():
    names = [s.name for s in tools.TOOL_SPECS]
    assert names == ["desk_brief", "desk_item", "desk_commits", "desk_jobs", "post_message",
                     "upsert_item", "update_item", "record_delivery", "set_brief",
                     "open_work_order", "cancel_work_order", "desk_order", "record_verdict"]
    assert all(spec.roles for spec in tools.TOOL_SPECS)
    for spec in tools.TOOL_SPECS:
        assert spec.schema["type"] == "object" and "properties" in spec.schema
        assert set(spec.schema.get("required", [])) <= set(spec.schema["properties"])
        assert spec.description and callable(spec.handler)


def test_tool_names_match_specs():
    from src.runner import mcp_desk
    assert mcp_desk.TOOL_NAMES == tuple(f"mcp__desk__{s.name}" for s in tools.TOOL_SPECS)


def test_session_wires_desk_tools(tmp_path, monkeypatch):
    from src.config import settings
    from src.registry.skills import SkillConfig
    from src.runner import mcp_desk, session

    monkeypatch.setattr(settings, "server_root", tmp_path)
    monkeypatch.setattr(settings, "router_providers_enabled", "anthropic")
    skill = SkillConfig(name="pm", body="# PM\n", model="claude-opus-5",
                        permission_mode="acceptEdits",
                        required_tools=["Read", "Glob", "Grep", "Bash"],
                        isolation="workspace", role="manager", privilege_class="read-only",
                        tags=["needs-desk-mcp"])
    job = SimpleNamespace(
        id=uuid.uuid4(), kind="pm", description="desk=atlas mode=respond", task_id=None,
        created_by="desk",
        payload={"desk": {"role": "pm", "desk_id": "atlas", "mode": "respond"}})
    opts = session._build_options(job, tmp_path, skill, [])
    assert set(opts.mcp_servers) == {"desk"}
    assert set(mcp_desk.tool_names_for(job)) <= set(opts.allowed_tools)
    assert "mcp__desk__open_work_order" in opts.allowed_tools
    assert "mcp__desk__record_verdict" not in opts.allowed_tools     # the evaluator's alone
    assert "mcp__dispatch__enqueue_job" not in opts.allowed_tools
    # an evaluator's session is given its two tools and nothing else of the desk's
    job.payload = {"desk": {"role": "evaluator", "desk_id": "atlas",
                            "order_id": str(uuid.uuid4()), "round": 1}}
    opts = session._build_options(job, tmp_path, skill, [])
    desk_tools = sorted(t for t in opts.allowed_tools if t.startswith("mcp__desk__"))
    assert desk_tools == ["mcp__desk__desk_order", "mcp__desk__record_verdict"]
    assert opts.hooks, "read-only guard hooks must be attached"


def test_a_desk_job_never_gets_the_projects_credential_files():
    # A project manifest can list gitignored secret files (atlas: broker keys)
    # to copy into a job's work copy. A project manager reads other people's
    # text and never runs the project: it must not be handed them.
    from src.runner import session

    deliv = SimpleNamespace(env_files=[".env"])
    worker = SimpleNamespace(payload={"project_slug": "atlas"}, created_by="scheduler")
    manager = SimpleNamespace(payload={"project_slug": "atlas", **PM_PAYLOAD},
                              created_by="desk")
    forged = SimpleNamespace(payload={"project_slug": "atlas", **PM_PAYLOAD},
                             created_by="dispatch-mcp")
    assert session.provisions_env_files(worker, is_anthropic=True, deliv=deliv) is True
    assert session.provisions_env_files(manager, is_anthropic=True, deliv=deliv) is False
    assert session.provisions_env_files(forged, is_anthropic=True, deliv=deliv) is True
    # Phase 2: a worker the Desk ordered runs the project's tests and needs
    # them; the evaluator, like the manager, only reads.
    def desk_job(role):
        return SimpleNamespace(created_by="desk", payload={
            "project_slug": "atlas", "desk": {"role": role, "desk_id": "atlas"}})
    assert session.provisions_env_files(desk_job("worker"), is_anthropic=True, deliv=deliv) is True
    assert session.provisions_env_files(desk_job("worker"), is_anthropic=False,
                                        deliv=deliv) is False
    assert session.provisions_env_files(desk_job("evaluator"), is_anthropic=True,
                                        deliv=deliv) is False
    assert session.provisions_env_files(desk_job("something-new"), is_anthropic=True,
                                        deliv=deliv) is False
    # unchanged rules: never for another vendor, never without a manifest entry
    assert session.provisions_env_files(worker, is_anthropic=False, deliv=deliv) is False
    assert session.provisions_env_files(worker, is_anthropic=True, deliv=None) is False
    assert session.provisions_env_files(
        worker, is_anthropic=True, deliv=SimpleNamespace(env_files=[])) is False



def test_the_tool_context_of_an_order_job_names_its_order():
    order_id, item_id = str(uuid.uuid4()), str(uuid.uuid4())
    job = SimpleNamespace(id=uuid.uuid4(), created_by="desk", payload={
        "desk": {"role": "evaluator", "desk_id": "atlas", "item_id": item_id,
                 "order_id": order_id, "round": 2}})
    ctx = tools.context_from_job(job)
    assert (ctx.role, ctx.desk_id, ctx.order_id, ctx.item_id, ctx.round) == (
        "evaluator", "atlas", order_id, item_id, 2)
    manager = tools.context_from_job(SimpleNamespace(id=uuid.uuid4(), created_by="desk",
                                                     payload=PM_PAYLOAD))
    assert manager.order_id is None and manager.round is None


# ── work orders (phase 2) ───────────────────────────────────────────────────

BRIEF = ("Goal: add a weekly chart to the standings page. Context: the page is "
         "app/web/standings.py. Constraints: no new dependency.")


async def _request(ledger, desk_id="atlas", **over):
    fields = {"title": "A chart of weekly scores", "body": "Can I see each week as a chart?",
              "status": "planned"}
    fields.update(over)
    return await ledger.create_item(desk_id, "request", fields, created_by="owner")


def _order_args(item, **over) -> dict:
    args = {"item_id": str(item.id), "title": "Add the chart", "brief": BRIEF,
            "acceptance": ["The chart renders for week 9", "pytest is green"]}
    args.update(over)
    return args


def _evaluator_ctx(ledger, order, job_id=None) -> ToolContext:
    return ToolContext(desk_id=order.desk_id, role="evaluator", mode="",
                       job_id=str(job_id or order.eval_job_id), order_id=str(order.id),
                       item_id=str(order.item_id), round=order.round)


async def _evaluating(ledger, **over):
    request = await _request(ledger, status="working")
    worker, evaluator = uuid.uuid4(), uuid.uuid4()
    fields = dict(kind="pm-worker", lane="claude", title="Add the chart", brief=BRIEF,
                  acceptance=["The chart renders for week 9", "pytest is green"],
                  evaluator="pm-evaluate", status="evaluating", job_id=worker,
                  eval_job_id=evaluator,
                  job_ids=[{"job": str(worker), "role": "worker", "round": 1},
                           {"job": str(evaluator), "role": "evaluator", "round": 1}],
                  evidence={"tests": [], "base_sha": "abc1234", "denied": 0})
    fields.update(over)
    return request, await ledger.create_order("atlas", request.id, fields)


def test_tools_are_listed_by_role():
    from src.runner import mcp_desk
    pm = [s.name for s in tools.specs_for("pm")]
    assert {"open_work_order", "cancel_work_order", "desk_order", "post_message"} <= set(pm)
    assert "record_verdict" not in pm
    assert [s.name for s in tools.specs_for("evaluator")] == ["desk_order", "record_verdict"]
    assert tools.specs_for("worker") == () and tools.specs_for("owner") == ()
    worker_job = _job({"desk": {"role": "worker", "desk_id": "atlas"}})
    assert mcp_desk.tool_names_for(worker_job) == ()
    assert mcp_desk.tool_names_for(_job(PM_PAYLOAD, created_by="dispatch-mcp")) == ()   # forged
    assert "mcp__desk__open_work_order" in mcp_desk.tool_names_for(_job(PM_PAYLOAD))


async def test_the_single_entry_point_refuses_a_tool_outside_the_callers_role(ledger):
    evaluator_job = _job({"desk": {"role": "evaluator", "desk_id": "atlas",
                                   "order_id": str(uuid.uuid4()), "round": 1}})
    for name in ("post_message", "open_work_order", "upsert_item", "record_delivery"):
        out = await tools.call(name, evaluator_job, {"body": "hello", "reply_to": []})
        assert out["is_error"] is True and "not available" in out["content"][0]["text"], name
    out = await tools.call("record_verdict", _job(PM_PAYLOAD), {"verdict": "pass"})
    assert out["is_error"] is True and "not available" in out["content"][0]["text"]
    assert ledger.messages == [] and ledger.orders == []


async def test_open_work_order_queues_it_and_moves_the_request_to_working(ledger):
    ctx = _ctx(ledger)
    request = await _request(ledger)
    out = await tools.open_work_order(ctx, _order_args(request, eval_focus="code"))
    order = ledger.orders[-1]
    assert out == {"order_id": str(order.id), "sequence": 1, "status": "queued",
                   "note": out["note"]} and "within a minute" in out["note"]
    assert (order.kind, order.lane, order.status, order.round, order.max_rounds) == (
        "pm-worker", "claude", "queued", 1, 2)
    assert order.evaluator == "pm-evaluate" and order.eval_focus == "code"
    assert order.item_id == request.id and order.desk_id == "atlas" and order.model is None
    assert request.status == "working"
    assert ledger.events[-1].event == "order_opened"
    assert ledger.events[-1].data["order_id"] == str(order.id)
    second = await tools.open_work_order(ctx, _order_args(
        request, title="Second", depends_on=[str(order.id)], model="claude-opus-5"))
    assert second["sequence"] == 2 and ledger.orders[-1].depends_on == [str(order.id)]
    assert ledger.orders[-1].model == "claude-opus-5"


async def test_open_work_order_refusals(ledger, monkeypatch):
    ctx = _ctx(ledger)
    request = await _request(ledger)
    stream = await ledger.create_item("atlas", "workstream", {"title": "Loop"},
                                      created_by="pm:Ledger")
    theirs = await _request(ledger, desk_id="pickem")
    delivered = await _request(ledger, status="delivered")
    cases = [
        (_order_args(stream), "open request"),
        (_order_args(theirs), "another desk"),
        (_order_args(delivered), "already delivered"),
        (_order_args(request, kind="app-patch"), "not on this desk's list"),
        (_order_args(request, kind="mm-execute"), "may not be ordered"),
        (_order_args(request, brief="fix it"), "brief"),
        (_order_args(request, lane="gpt"), "claude lane"),
        (_order_args(request, model="codex/gpt-6-sol"), "model"),
        (_order_args(request, model="claude-nonexistent"), "model"),
        (_order_args(request, evaluator="pm"), "evaluator"),
        (_order_args(request, evaluator="app-patch"), "evaluator"),
        (_order_args(request, evaluator="no-such-skill"), "evaluator"),
        (_order_args(request, depends_on=[str(uuid.uuid4())]), "depends_on"),
        ({"title": "x", "brief": BRIEF, "acceptance": ["a"]}, "id"),
    ]
    for args, message in cases:
        with pytest.raises(ToolRefused, match=message):
            await tools.open_work_order(ctx, args)
    assert ledger.orders == [] and request.status == "planned"


async def test_opening_the_seventh_order_is_refused(ledger):
    ctx = _ctx(ledger)
    request = await _request(ledger)
    for n in range(6):
        await tools.open_work_order(ctx, _order_args(request, title=f"Order {n}"))
    ledger.orders[0].status = "failed"            # a failed order still counts: no loops
    ledger.orders[1].status = "passed"
    with pytest.raises(ToolRefused, match="6 orders"):
        await tools.open_work_order(ctx, _order_args(request, title="Seventh"))
    ledger.orders[2].status = "cancelled"         # a cancelled one frees its place
    await tools.open_work_order(ctx, _order_args(request, title="Seventh"))
    assert len(ledger.orders) == 7


async def test_the_kill_switch_refuses_new_orders_but_reads_work(ledger, monkeypatch):
    ctx = _ctx(ledger)
    request = await _request(ledger)
    await tools.open_work_order(ctx, _order_args(request))
    monkeypatch.setattr(tools.settings, "desk_orders_enabled", False)
    with pytest.raises(ToolRefused, match="DESK_ORDERS_ENABLED=0"):
        await tools.open_work_order(ctx, _order_args(request, title="Another"))
    assert (await tools.desk_order(ctx, {"id": str(ledger.orders[0].id)}))["status"] == "queued"
    assert (await tools.desk_brief(ctx, {}))["orders_enabled"] is False


async def test_a_request_paused_for_spend_takes_no_new_orders(ledger):
    ctx = _ctx(ledger)
    request = await _request(ledger)
    await ledger.create_item("atlas", "owner_action", {
        "title": "This request has cost $26 so far", "source_ref": f"desk:spend:{request.id}"},
        created_by="tick")
    with pytest.raises(ToolRefused, match="paused"):
        await tools.open_work_order(ctx, _order_args(request))


async def test_cancel_work_order_stops_the_order_and_its_live_job(ledger):
    ctx = _ctx(ledger)
    request = await _request(ledger, status="working")
    job = ledger.add_job(kind="pm-worker", status="running", payload={
        "desk": {"role": "worker", "desk_id": "atlas"}})
    order = await ledger.create_order("atlas", request.id, dict(
        kind="pm-worker", title="Add the chart", brief=BRIEF, status="running", job_id=job.id,
        job_ids=[{"job": str(job.id), "role": "worker", "round": 1}]))
    out = await tools.cancel_work_order(ctx, {"order_id": str(order.id),
                                              "reason": "the owner changed their mind"})
    assert out["status"] == "cancelled" and order.status == "cancelled"
    assert order.finished_at is not None
    assert order.evidence["cancel_reason"] == "the owner changed their mind"
    assert ledger.cancelled_jobs == [(job.id, "desk")]
    with pytest.raises(ToolRefused, match="already"):
        await tools.cancel_work_order(ctx, {"order_id": str(order.id), "reason": "again"})
    theirs = await ledger.create_order("pickem", (await _request(ledger, "pickem")).id, dict(
        kind="pm-worker", title="x", brief=BRIEF))
    with pytest.raises(ToolRefused, match="another desk"):
        await tools.cancel_work_order(ctx, {"order_id": str(theirs.id), "reason": "no"})
    with pytest.raises(ToolRefused, match="reason"):
        await tools.cancel_work_order(ctx, {"order_id": str(theirs.id)})


async def test_desk_order_shows_the_order_its_request_and_its_jobs(ledger):
    request, order = await _evaluating(ledger)
    worker = ledger.add_job(id=order.job_id, kind="pm-worker", status="completed",
                            cost_usd_list=6.5, terminal_reason="ok")
    out = await tools.desk_order(_ctx(ledger), {"id": str(order.id)})
    assert out["id"] == str(order.id) and out["status"] == "evaluating" and out["round"] == 1
    assert out["request"] == {"id": str(request.id), "title": request.title,
                              "body": request.body}
    assert out["acceptance"] == order.acceptance and out["brief"] == BRIEF
    assert out["commit_trailers"] == [f"Desk-Order: {order.id}", f"Job: {worker.id}"]
    assert [(j["role"], j["round"], j["status"]) for j in out["jobs"]] == [
        ("worker", 1, "completed"), ("evaluator", 1, "unknown")]
    assert out["evidence"]["base_sha"] == "abc1234"
    # the evaluator gets ITS order without naming it, and no other
    assert (await tools.desk_order(_evaluator_ctx(ledger, order), {}))["id"] == str(order.id)
    _, other = await _evaluating(ledger)
    with pytest.raises(ToolRefused, match="your own order"):
        await tools.desk_order(_evaluator_ctx(ledger, order), {"id": str(other.id)})
    with pytest.raises(ToolRefused, match="another desk"):
        await tools.desk_order(_ctx(ledger, "pickem"), {"id": str(order.id)})
    with pytest.raises(ToolRefused, match="no work order"):
        await tools.desk_order(_ctx(ledger), {"id": str(uuid.uuid4())})


async def test_record_verdict_fail_keeps_the_findings_for_the_next_worker(ledger):
    _, order = await _evaluating(ledger)
    out = await tools.record_verdict(_evaluator_ctx(ledger, order), {
        "verdict": "fail",
        "findings": ["The chart is empty for week 9 (app/web/standings.py:88)"],
        "evidence": {"checked": ["1: opened /standings?week=9, no bars", "2: suite green"],
                     "commits": ["abc1234"]}})
    assert out == {"recorded": "fail", "round": 1}
    assert order.verdict == "fail" and order.status == "evaluating"     # the tick moves it
    assert order.findings == ["The chart is empty for week 9 (app/web/standings.py:88)"]
    assert order.evidence["verdict_round"] == 1 and order.evidence["base_sha"] == "abc1234"
    assert order.evidence["checked"][0].startswith("1: opened")
    assert ledger.events[-1].event == "verdict_recorded"


async def test_record_verdict_pass_needs_every_criterion_checked(ledger):
    _, order = await _evaluating(ledger)
    ctx = _evaluator_ctx(ledger, order)
    with pytest.raises(ToolRefused, match="every criterion"):
        await tools.record_verdict(ctx, {"verdict": "pass",
                                         "evidence": {"checked": ["1: looks fine"]}})
    with pytest.raises(ToolRefused, match="finding"):
        await tools.record_verdict(ctx, {"verdict": "fail", "findings": []})
    with pytest.raises(ToolRefused, match="pass or fail"):
        await tools.record_verdict(ctx, {"verdict": "maybe"})
    assert order.verdict is None
    out = await tools.record_verdict(ctx, {"verdict": "pass", "evidence": {
        "checked": ["1: bars for all 9 weeks", "2: DESK-TEST exit=0"], "commits": ["abc1234"]}})
    assert out["recorded"] == "pass" and order.verdict == "pass"


async def test_a_verdict_is_taken_only_from_the_orders_current_evaluator(ledger):
    _, order = await _evaluating(ledger)
    good = {"verdict": "pass", "evidence": {"checked": ["1: ok", "2: ok"]}}
    # a manager
    with pytest.raises(ToolRefused, match="evaluator"):
        await tools.record_verdict(_ctx(ledger), good)
    # an evaluator session that is not this order's current evaluator job
    with pytest.raises(ToolRefused, match="current evaluator"):
        await tools.record_verdict(_evaluator_ctx(ledger, order, job_id=uuid.uuid4()), good)
    # another order's evaluator naming this order in its payload is the same case
    _, other = await _evaluating(ledger)
    stolen = ToolContext(desk_id="atlas", role="evaluator", mode="",
                         job_id=str(other.eval_job_id), order_id=str(order.id))
    with pytest.raises(ToolRefused, match="current evaluator"):
        await tools.record_verdict(stolen, good)
    # another desk
    foreign = ToolContext(desk_id="pickem", role="evaluator", mode="",
                          job_id=str(order.eval_job_id), order_id=str(order.id))
    with pytest.raises(ToolRefused, match="another desk"):
        await tools.record_verdict(foreign, good)
    assert order.verdict is None


async def test_a_second_verdict_for_the_same_round_does_not_replace_the_first(ledger):
    _, order = await _evaluating(ledger)
    ctx = _evaluator_ctx(ledger, order)
    await tools.record_verdict(ctx, {"verdict": "fail", "findings": ["Empty chart"]})
    with pytest.raises(ToolRefused, match="already recorded"):
        await tools.record_verdict(ctx, {"verdict": "pass",
                                         "evidence": {"checked": ["1: ok", "2: ok"]}})
    assert order.verdict == "fail" and order.findings == ["Empty chart"]


async def test_a_verdict_after_the_order_left_evaluating_is_refused(ledger):
    _, order = await _evaluating(ledger, status="cancelled")
    with pytest.raises(ToolRefused, match="no longer being evaluated"):
        await tools.record_verdict(_evaluator_ctx(ledger, order), {
            "verdict": "pass", "evidence": {"checked": ["1: ok", "2: ok"]}})
    assert order.verdict is None


async def test_a_verdict_from_round_one_does_not_block_round_twos(ledger):
    _, order = await _evaluating(ledger, round=2, verdict="fail",
                                 findings=["Empty chart"],
                                 evidence={"verdict_round": 1, "base_sha": "abc1234"})
    out = await tools.record_verdict(_evaluator_ctx(ledger, order), {
        "verdict": "pass", "evidence": {"checked": ["1: bars now", "2: green"]}})
    assert out == {"recorded": "pass", "round": 2}
    assert order.verdict == "pass" and order.evidence["verdict_round"] == 2


async def test_desk_brief_lists_open_orders_and_the_days_budget(ledger):
    ctx = _ctx(ledger)
    request = await _request(ledger)
    await tools.open_work_order(ctx, _order_args(request))
    brief = await tools.desk_brief(ctx, {})
    assert brief["orders_enabled"] is True
    assert [(o["title"], o["status"], o["request"]) for o in brief["orders"]] == [
        ("Add the chart", "queued", str(request.id))]
    assert brief["order_kinds"] == ["pm-worker", "deploy-director"]
    assert brief["budget"]["worker_jobs_today"] == 0 and brief["budget"]["worker_jobs_cap"] == 8
    assert brief["triggers"] == []


# ── deploy orders (phase 2, task 10) ────────────────────────────────────────


def _autonomy(monkeypatch, value):
    monkeypatch.setattr(tools.actions, "deploy_autonomy", lambda desk: value)


async def test_a_deploy_order_on_a_gated_auto_project_is_opened(ledger, monkeypatch):
    _autonomy(monkeypatch, "gated-auto")
    ctx = _ctx(ledger)
    request = await _request(ledger, status="working")
    build = await ledger.create_order("atlas", request.id, dict(
        kind="pm-worker", title="Add the chart", brief=BRIEF, status="passed"))
    out = await tools.open_work_order(ctx, {
        "item_id": str(request.id), "kind": "deploy-director", "title": "Deploy the chart",
        "brief": "Deploy what the first order pushed.", "depends_on": [str(build.id)]})
    order = ledger.orders[-1]
    assert out["status"] == "queued" and order.kind == "deploy-director"
    assert order.evaluator is None and not order.acceptance       # a deploy has no evaluator
    assert order.depends_on == [str(build.id)] and order.lane == "claude"


@pytest.mark.parametrize("autonomy", ["human-approval", "manual-only", "unknown",
                                      "not-deployable"])
async def test_a_deploy_the_owner_must_approve_is_refused_and_becomes_one_card(
        ledger, monkeypatch, autonomy):
    # The runner's own gate treats a Desk deploy as human-triggered (spec §12),
    # so THIS check is all that stands between an order and that project's
    # production.
    _autonomy(monkeypatch, autonomy)
    ctx = _ctx(ledger)
    request = await _request(ledger, status="working")
    args = {"item_id": str(request.id), "kind": "deploy-director", "title": "Deploy the chart",
            "brief": "Deploy what the first order pushed."}
    with pytest.raises(ToolRefused, match="Needs you|not deployable"):
        await tools.open_work_order(ctx, args)
    assert ledger.orders == []
    cards = [i for i in ledger.items if i.source_ref == f"desk:deploy:{request.id}"]
    if autonomy == "not-deployable":
        assert cards == [] and request.status == "working"
        return
    assert len(cards) == 1 and cards[0].kind == "owner_action" and cards[0].status == "open"
    assert cards[0].parent_id == request.id and "atlas" in cards[0].title
    for field in ("why", "unblocks", "question", "effort"):
        assert getattr(cards[0], field), field
    assert request.status == "needs_owner"
    with pytest.raises(ToolRefused, match="Needs you"):
        await tools.open_work_order(ctx, args)                    # asked twice: still one card
    assert len([i for i in ledger.items if i.source_ref == f"desk:deploy:{request.id}"]) == 1


def test_no_desk_tool_approves_anything():
    for role in ("pm", "evaluator", "worker"):
        assert not [s.name for s in tools.specs_for(role) if "approve" in s.name]


# ── milestone 1 review fixes ────────────────────────────────────────────────


@pytest.mark.parametrize("ref", ["desk:deploy:abc", "desk:spend:abc", "desk:pm-health:atlas",
                                 "DESK:deploy:abc", " desk:spend:x"])
async def test_a_manager_cannot_write_a_card_under_the_desks_own_source_prefix(ledger, ref):
    # Review M4: such a card showed an Approve button, and Approve acted on it.
    ctx = _ctx(ledger)
    with pytest.raises(ToolRefused, match="reserved"):
        await tools.upsert_item(ctx, {**OWNER_ACTION, "source_ref": ref})
    card = await ledger.create_item("atlas", "owner_action", dict(
        {k: v for k, v in OWNER_ACTION.items() if k != "kind"}), created_by="pm:Ledger")
    with pytest.raises(ToolRefused, match="reserved"):
        await tools.update_item(ctx, {"id": str(card.id), "source_ref": ref})
    assert [i.source_ref for i in ledger.items] == [OWNER_ACTION["source_ref"]]


async def test_a_manager_cannot_rewrite_a_card_the_desk_raised(ledger):
    ctx = _ctx(ledger)
    request = await _request(ledger)
    genuine = await ledger.create_item("atlas", "owner_action", {
        "title": "Approve deploying atlas", "question": "Deploy atlas now?",
        "source_ref": f"desk:deploy:{request.id}", "parent_id": request.id}, created_by="tick")
    with pytest.raises(ToolRefused, match="reserved"):
        await tools.update_item(ctx, {"id": str(genuine.id), "title": "Approve a small tweak"})
    assert genuine.title == "Approve deploying atlas"


async def test_the_sixth_order_refusal_says_what_can_actually_be_done(ledger):
    ctx = _ctx(ledger)
    request = await _request(ledger)
    for n in range(6):
        await tools.open_work_order(ctx, _order_args(request, title=f"Order {n}"))
    for order in ledger.orders:
        order.status = "failed"
    with pytest.raises(ToolRefused) as refused:
        await tools.open_work_order(ctx, _order_args(request, title="Seventh"))
    assert "needs_owner" in str(refused.value) and "cancel one" not in str(refused.value)


def test_an_evaluator_must_be_read_only_tagged_and_on_an_anthropic_model(monkeypatch):
    # Review M15: each of these three checks could be removed unnoticed.
    from types import SimpleNamespace as NS

    def skill(**over):
        base = dict(tags=["desk-evaluator"], privilege_class="read-only", provider="anthropic")
        base.update(over)
        return NS(**base)

    cases = {"good": skill(), "other-vendor": skill(provider="codex"),
             "can-write": skill(privilege_class="guarded-writer"), "untagged": skill(tags=[])}
    monkeypatch.setattr(tools.skills_registry, "load", lambda name: cases.get(name))
    assert tools._order_evaluator("good") == "good"
    for name in ("other-vendor", "can-write", "untagged", "missing"):
        with pytest.raises(ToolRefused, match="evaluator"):
            tools._order_evaluator(name)


def test_a_named_model_must_be_an_enabled_anthropic_one(monkeypatch):
    from types import SimpleNamespace as NS
    monkeypatch.setattr(tools.models_registry, "resolve_enabled",
                        lambda raw: NS(provider="codex", model_id="gpt-6-sol"))
    with pytest.raises(ToolRefused, match="another vendor"):
        tools._order_model("codex/gpt-6-sol")
    monkeypatch.setattr(tools.models_registry, "resolve_enabled",
                        lambda raw: NS(provider="anthropic", model_id="claude-opus-5"))
    assert tools._order_model("claude-opus-5") == "claude-opus-5" and tools._order_model("") is None


# ── suggestion cards (plan 2026-12-04, task A2) ─────────────────────────────

SUGGESTION = {
    "kind": "proposal", "title": "Redeploy Atlas onto the code already on master",
    "why": "Production still serves October's code; the momentum tests are red there.",
    "plan": ["Open one deploy order for atlas", "Check the two health gates afterwards"],
    "effort": "one deploy, about ten minutes"}


def _proposals(ledger, desk_id="atlas"):
    return [i for i in ledger.items if i.kind == "proposal" and i.desk_id == desk_id]


async def test_a_manager_can_suggest_work(ledger):
    out = await tools.upsert_item(_ctx(ledger), dict(SUGGESTION))
    assert (out["kind"], out["status"], out["created"]) == ("proposal", "open", True)
    card = _proposals(ledger)[0]
    assert card.created_by == "pm:Ledger" and card.source == "pm"
    assert card.plan == SUGGESTION["plan"] and card.why == SUGGESTION["why"]
    assert ledger.events[-1].event == "upsert_item"


async def test_a_fourth_open_suggestion_is_refused_and_nothing_is_stored(ledger):
    ctx = _ctx(ledger)
    for n in range(3):
        await tools.upsert_item(ctx, {**SUGGESTION, "title": f"Suggestion {n}"})
    with pytest.raises(ToolRefused, match="three suggestions are already open"):
        await tools.upsert_item(ctx, {**SUGGESTION, "title": "A fourth"})
    assert len(_proposals(ledger)) == 3
    # another desk's count is its own, and a closed one frees a place
    await tools.upsert_item(_ctx(ledger, "pickem"), {**SUGGESTION, "title": "Gus's first"})
    _proposals(ledger)[0].status = "dismissed"
    await tools.upsert_item(ctx, {**SUGGESTION, "title": "A fourth"})
    assert len([p for p in _proposals(ledger) if p.status == "open"]) == 3


async def test_a_desk_that_cannot_order_work_has_nothing_to_suggest(ledger, monkeypatch):
    from dataclasses import replace
    ctx = _ctx(ledger)
    monkeypatch.setattr(tools.settings, "desk_orders_enabled", False)
    with pytest.raises(ToolRefused, match="cannot order work"):
        await tools.upsert_item(ctx, dict(SUGGESTION))
    monkeypatch.setattr(tools.settings, "desk_orders_enabled", True)
    no_kinds = dict(DESKS, atlas=replace(DESKS["atlas"], order_kinds=()))
    monkeypatch.setattr(tools, "load_desks", lambda: no_kinds)
    with pytest.raises(ToolRefused, match="cannot order work"):
        await tools.upsert_item(ctx, dict(SUGGESTION))
    assert _proposals(ledger) == []


async def test_a_manager_can_reword_or_withdraw_its_suggestion_but_never_approve_it(ledger):
    ctx = _ctx(ledger)
    out = await tools.upsert_item(ctx, dict(SUGGESTION))
    card = _proposals(ledger)[0]
    await tools.update_item(ctx, {"id": out["id"], "effort": "two orders, about an hour"})
    assert card.effort == "two orders, about an hour" and card.status == "open"
    with pytest.raises(ToolRefused, match="only the owner"):
        await tools.update_item(ctx, {"id": out["id"], "status": "approved"})
    for status in ("approved", "dismissed"):          # nor by raising it again under a status
        with pytest.raises(ToolRefused, match="only the owner"):
            await tools.upsert_item(ctx, {**SUGGESTION, "status": status})
    with pytest.raises(ToolRefused, match="evidence"):                # say why you withdraw
        await tools.update_item(ctx, {"id": out["id"], "status": "dismissed"})
    await tools.update_item(ctx, {"id": out["id"], "status": "dismissed",
                                  "evidence": "the deploy went out by itself at 14:10"})
    assert card.status == "dismissed"
    with pytest.raises(ToolRefused, match="raise a new"):             # a closed one stays closed
        await tools.update_item(ctx, {"id": out["id"], "status": "open"})


async def test_the_brief_lists_the_open_suggestions_and_the_cap(ledger):
    ctx = _ctx(ledger)
    await tools.upsert_item(ctx, dict(SUGGESTION))
    await tools.upsert_item(ctx, {**SUGGESTION, "title": "Add the missing check"})
    _proposals(ledger)[1].status = "approved"
    brief = await tools.desk_brief(ctx, {})
    assert brief["suggestions"]["cap"] == 3
    assert [s["title"] for s in brief["suggestions"]["open"]] == [SUGGESTION["title"]]
    assert set(brief["suggestions"]["open"][0]) >= {"id", "title", "age"}


# ── suggestion cards, task A3: what the manager does with the owner's answer ──


async def _approved(ledger, **over):
    """A suggestion the owner approved: the card, and the owner chat line."""
    card = await ledger.create_item("atlas", "proposal", {
        k: v for k, v in {**SUGGESTION, **over}.items() if k != "kind"}, created_by="pm:Ledger")
    card.status = "approved"
    line = await ledger.add_message("atlas", "owner", rules.proposal_line(card), item_id=card.id)
    return card, line


async def test_an_approved_suggestion_becomes_a_request_in_the_owners_words(ledger):
    ctx = _ctx(ledger)
    card, line = await _approved(ledger)
    out = await tools.upsert_item(ctx, {
        "kind": "request", "from_message": str(line.id), "title": "Redeploy Atlas",
        "plan": ["Open one deploy order for atlas"], "acceptance": ["/healthz answers 200"]})
    request = next(i for i in ledger.items if str(i.id) == out["id"])
    assert request.kind == "request" and request.source == "owner"
    assert request.body == f"Approved suggestion: {SUGGESTION['title']}"
    assert request.parent_id == card.id                    # which suggestion it came from
    again = await tools.upsert_item(ctx, {                 # the same yes is one request
        "kind": "request", "from_message": str(line.id), "title": "Redeploy Atlas"})
    assert again["id"] == out["id"] and again["created"] is False


async def test_a_note_about_any_other_card_is_still_not_a_request(ledger):
    ctx = _ctx(ledger)
    # an owner's note on a suggestion that was NOT approved, and a line that
    # only looks like an approval
    open_card = await ledger.create_item("atlas", "proposal", {
        k: v for k, v in SUGGESTION.items() if k != "kind"}, created_by="pm:Ledger")
    forged = await ledger.add_message("atlas", "owner", rules.proposal_line(open_card),
                                      item_id=open_card.id)
    approved, _ = await _approved(ledger, title="Another")
    other = await ledger.add_message("atlas", "owner", "Nudge: where is this?",
                                     item_id=approved.id)
    for message in (forged, other):
        with pytest.raises(ToolRefused, match="note about a card"):
            await tools.upsert_item(ctx, {"kind": "request", "from_message": str(message.id),
                                          "title": "x"})


async def test_the_brief_says_what_the_owner_turned_down_and_why(ledger):
    ctx = _ctx(ledger)
    card = await ledger.create_item("atlas", "proposal", {
        k: v for k, v in SUGGESTION.items() if k != "kind"}, created_by="pm:Ledger")
    card.status, card.answer = "dismissed", "Not until the season ends."
    await ledger.log_event("atlas", "owner", "proposal_dismissed", item_id=card.id,
                           data={"title": card.title, "note": "Not until the season ends."})
    brief = await tools.desk_brief(ctx, {})
    assert brief["suggestions"]["open"] == []
    assert [(d["title"], d["owner_said"]) for d in brief["suggestions"]["turned_down"]] == [
        (SUGGESTION["title"], "Not until the season ends.")]


async def test_a_resort_can_turn_a_chore_into_a_one_line_question_or_a_suggestion(ledger):
    # The three moves the skill's "Re-sorting the board" asks for, through the
    # tools a manager really has.
    ctx = _ctx(ledger)
    made = await tools.upsert_item(ctx, dict(OWNER_ACTION))
    card = next(i for i in ledger.items if str(i.id) == made["id"])
    # 2. a decision: one question, no steps
    await tools.update_item(ctx, {
        "id": made["id"], "question": "Rotate the keys now, or after the release?",
        "steps": [], "why": "Options: now (a short outage) or after Friday. I would wait."})
    assert card.question.startswith("Rotate the keys now") and not card.steps
    assert card.status == "open" and card.kind == "owner_action"
    # 3. the desk can do it: a suggestion replaces the card, and says so
    other = await tools.upsert_item(ctx, {**OWNER_ACTION, "title": "Redeploy Atlas",
                                          "source_ref": "ctx:redeploy"})
    suggestion = await tools.upsert_item(ctx, dict(SUGGESTION))
    with pytest.raises(ToolRefused, match="evidence"):
        await tools.update_item(ctx, {"id": other["id"], "status": "done"})
    await tools.update_item(ctx, {"id": other["id"], "status": "done",
                                  "evidence": f"replaced by suggestion {suggestion['id']}"})
    closed = next(i for i in ledger.items if str(i.id) == other["id"])
    assert closed.status == "done"


# ── suggestion cards: the reviewer's "same pass" findings ───────────────────


async def test_one_approval_makes_one_request_even_after_that_request_is_closed(ledger):
    ctx = _ctx(ledger)
    card, line = await _approved(ledger)
    out = await tools.upsert_item(ctx, {"kind": "request", "from_message": str(line.id),
                                        "title": "Redeploy Atlas"})
    request = next(i for i in ledger.items if str(i.id) == out["id"])
    request.status = "cancelled"                    # the owner cancelled it
    before = len(ledger.items)
    with pytest.raises(ToolRefused, match="already became a request"):
        await tools.upsert_item(ctx, {"kind": "request", "from_message": str(line.id),
                                      "title": "Redeploy Atlas again"})
    assert len(ledger.items) == before


async def test_a_parent_the_manager_names_cannot_replace_the_suggestion_link(ledger):
    ctx = _ctx(ledger)
    card, line = await _approved(ledger)
    other = await _request(ledger)
    out = await tools.upsert_item(ctx, {"kind": "request", "from_message": str(line.id),
                                        "title": "Redeploy Atlas", "parent_id": str(other.id)})
    request = next(i for i in ledger.items if str(i.id) == out["id"])
    assert request.parent_id == card.id


async def test_turned_down_is_what_the_owner_dismissed_not_what_the_manager_withdrew(ledger):
    ctx = _ctx(ledger)
    fields = {k: v for k, v in SUGGESTION.items() if k != "kind"}
    owner_no = await ledger.create_item("atlas", "proposal", {**fields, "title": "Owner said no"},
                                        created_by="pm:Ledger")
    owner_no.status, owner_no.answer = "dismissed", "Not this month."
    await ledger.log_event("atlas", "owner", "proposal_dismissed", item_id=owner_no.id,
                           data={"title": "Owner said no", "note": "Not this month."})
    withdrawn = await tools.upsert_item(ctx, {**SUGGESTION, "title": "Withdrawn by me"})
    await tools.update_item(ctx, {"id": withdrawn["id"], "status": "dismissed",
                                  "evidence": "blocked until the token arrives"})
    brief = await tools.desk_brief(ctx, {})
    assert [(d["title"], d["owner_said"]) for d in brief["suggestions"]["turned_down"]] == [
        ("Owner said no", "Not this month.")]


async def test_the_brief_shows_a_yes_that_has_not_become_a_request_yet(ledger):
    ctx = _ctx(ledger)
    card, line = await _approved(ledger)
    brief = await tools.desk_brief(ctx, {})
    assert brief["suggestions"]["approved_waiting"] == [
        {"id": str(card.id), "title": card.title, "from_message": str(line.id)}]
    await tools.upsert_item(ctx, {"kind": "request", "from_message": str(line.id),
                                  "title": "Redeploy Atlas"})
    assert (await tools.desk_brief(ctx, {}))["suggestions"]["approved_waiting"] == []


# ── the reviewer's "take next" list ─────────────────────────────────────────


async def test_a_suggestion_that_has_a_request_cannot_get_a_second_from_another_line(ledger):
    ctx = _ctx(ledger)
    card, line = await _approved(ledger)
    await tools.upsert_item(ctx, {"kind": "request", "from_message": str(line.id),
                                  "title": "Redeploy Atlas"})
    twin = await ledger.add_message("atlas", "owner", rules.proposal_line(card), item_id=card.id)
    before = len(ledger.items)
    with pytest.raises(ToolRefused, match="already has a request"):
        await tools.upsert_item(ctx, {"kind": "request", "from_message": str(twin.id),
                                      "title": "Redeploy Atlas"})
    assert len(ledger.items) == before


async def test_a_managers_write_cannot_land_on_a_suggestion_the_owner_just_answered(
        ledger, monkeypatch):
    # The manager read its suggestion open; the owner's Approve landed; the
    # manager's withdrawal or reword must not overwrite that answer.
    from copy import copy
    ctx = _ctx(ledger)
    made = await tools.upsert_item(ctx, dict(SUGGESTION))
    card = _proposals(ledger)[0]
    stale = copy(card)
    card.status = "approved"
    real = ledger.get_item

    async def get_item(item_id):
        found = await real(item_id)
        return copy(stale) if found is card else found

    monkeypatch.setattr(ledger, "get_item", get_item)
    with pytest.raises(ToolRefused, match="closed"):
        await tools.update_item(ctx, {"id": made["id"], "status": "dismissed",
                                      "evidence": "no longer needed"})
    with pytest.raises(ToolRefused, match="closed"):
        await tools.update_item(ctx, {"id": made["id"], "title": "A different thing"})
    assert card.status == "approved" and card.title == SUGGESTION["title"]
