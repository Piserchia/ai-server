"""The project manager's tools: what a PM session may read and write."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.desk import tools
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
                          "working", "blocked", "recent_deliveries", "lessons",
                          "orders_enabled", "budget"}
    assert brief["you"] == {"name": "Ledger", "voice": "Dry. Numbers first.", "generation": 1,
                            "desk": "Atlas", "mode": "standup"}
    assert brief["desk"]["projects"] == ["atlas"] and brief["desk"]["primary"] == "atlas"
    assert "CHANGELOG.md" in brief["desk"]["sources"]
    assert [m["body"] for m in brief["unanswered"]] == ["why did the build fail?"]
    assert [c["title"] for c in brief["working"]] == ["Add a chart"]
    assert [c["title"] for c in brief["blocked"]] == ["Trader loop"]
    assert [c["title"] for c in brief["needs_you"]] == ["Rotate the keys"]
    assert brief["lessons"] == [] and brief["orders_enabled"] is False
    assert brief["budget"] == {"week_overhead_usd": 0.0, "limit_usd": 40.0}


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
    with pytest.raises(ToolRefused, match="later phase"):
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
                     "upsert_item", "update_item", "record_delivery", "set_brief"]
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
    assert set(mcp_desk.TOOL_NAMES) <= set(opts.allowed_tools)
    assert "mcp__dispatch__enqueue_job" not in opts.allowed_tools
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
