"""Things the owner or the tick does to the ledger: hire, wake a PM, post a
message, act on a card."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from src.config import settings
from src.db import QUEUE_JOBS
from src.desk import actions, rules
from src.desk.actions import ActionRefused, NotFound
from src.desk.config import load_desks
from tests.desk_fakes import FakeStore

REPO = Path(__file__).resolve().parent.parent
DESKS = load_desks(REPO / "desk.yml")


@pytest.fixture
async def desk(monkeypatch, fake_redis):
    fake = FakeStore()
    monkeypatch.setattr(actions, "store", fake)
    monkeypatch.setattr(actions, "async_session", fake.session_factory())
    monkeypatch.setattr(actions, "redis", fake_redis)
    monkeypatch.setattr(actions, "load_desks", lambda: DESKS)
    monkeypatch.setattr(settings, "desk_enabled", True)
    # Pinned: the deploy gate runs with production's .env exported.
    monkeypatch.setattr(settings, "desk_owner_wakes_per_day", 30)
    monkeypatch.setattr(settings, "desk_request_pause_usd", 25.0)
    monkeypatch.setattr(settings, "desk_worker_session_s", 4500)
    monkeypatch.setattr(settings, "desk_workers_at_once", 4)
    monkeypatch.setattr(settings, "desk_orders_enabled", True)
    await fake.hire_manager("atlas", "Ledger", "dry")
    await fake.hire_manager("platform", "Alfred", "butler")
    fake.redis = fake_redis
    return fake


async def _queue(fake) -> list[str]:
    return await fake.redis.lrange(QUEUE_JOBS, 0, -1)


OWNER_ACTION = {"title": "Rotate the keys", "why": "leaked", "unblocks": "the deploy",
                "steps": ["do it"], "effort": "5 min", "source_ref": "ctx:40"}


# ── job shape ───────────────────────────────────────────────────────────────

def test_pm_job_description_and_payload():
    atlas = DESKS["atlas"]
    assert actions.pm_job_description(atlas, "respond") == "desk=atlas mode=respond"
    long = actions.pm_job_description(atlas, "respond", "x" * 900)
    assert long.startswith("desk=atlas mode=respond — ") and len(long) <= 26 + 300
    assert actions.pm_job_payload(atlas, "respond") == {
        "project_slug": "atlas", "desk": {"role": "pm", "desk_id": "atlas", "mode": "respond"}}
    assert actions.pm_job_payload(atlas, "standup", model="claude-sonnet-4-6")["model"] == (
        "claude-sonnet-4-6")


def test_payload_omits_project_slug_for_platform():
    payload = actions.pm_job_payload(DESKS["platform"], "intake")
    assert "project_slug" not in payload and payload["desk"]["desk_id"] == "platform"


# ── enqueue_pm ──────────────────────────────────────────────────────────────

async def test_enqueue_pm_creates_a_queued_desk_job(desk):
    job = await actions.enqueue_pm("atlas", "respond", source="owner", note="hello")
    assert job.kind == "pm" and job.status == "queued" and job.created_by == "desk"
    assert job.origin_channel == "system" and job.origin_ref == "desk"
    assert job.description == "desk=atlas mode=respond — hello"
    assert await _queue(desk) == [str(job.id)]
    assert desk.event_names("atlas") == ["pm_wake_owner"]
    assert desk.events[0].job_id == job.id and desk.events[0].data == {"mode": "respond"}


async def test_owner_message_enqueues_once(desk):
    await desk.redis.rpush(QUEUE_JOBS, "someone-elses-job")
    first = await actions.post_owner_message("atlas", "why did the build fail?")
    second = await actions.post_owner_message("atlas", "and when is it fixed?")
    assert [m.body for m in desk.messages] == [
        "why did the build fail?", "and when is it fixed?"]
    assert first.author == second.author == "owner"
    pm_jobs = [j for j in desk.jobs if j.kind == "pm"]
    assert len(pm_jobs) == 1
    # at the FRONT of a queue that already held another job
    assert await _queue(desk) == [str(pm_jobs[0].id), "someone-elses-job"]


async def test_running_pm_does_not_block_a_new_wake(desk):
    desk.add_job(status="running")
    job = await actions.enqueue_pm("atlas", "respond", source="owner")
    assert job is not None
    # ... but a second one while that is queued is refused
    assert await actions.enqueue_pm("atlas", "respond", source="owner") is None


async def test_other_desks_job_does_not_block(desk):
    desk.add_job(payload={"desk": {"role": "pm", "desk_id": "platform", "mode": "respond"}})
    assert await actions.enqueue_pm("atlas", "respond", source="owner") is not None


async def test_paused_manager_is_not_woken(desk):
    manager = await desk.current_manager("atlas")
    manager.status = "paused"
    assert await actions.enqueue_pm("atlas", "respond", source="owner") is None
    assert await _queue(desk) == []
    # the owner's message is still kept
    await actions.post_owner_message("atlas", "hello?")
    assert len(desk.messages) == 1 and await _queue(desk) == []


async def test_desk_without_a_manager_is_not_woken(desk):
    assert await actions.enqueue_pm("pickem", "respond", source="owner") is None


async def test_standup_runs_on_sonnet(desk):
    job = await actions.enqueue_pm("atlas", "standup", source="system")
    assert job.payload["model"] == "claude-sonnet-4-6"
    assert desk.event_names("atlas") == ["pm_wake_system"]
    assert await _queue(desk) == [str(job.id)]            # tail push, not front


async def test_manager_model_override_wins(desk):
    (await desk.current_manager("atlas")).model = "claude-opus-4-8"
    job = await actions.enqueue_pm("atlas", "standup", source="system")
    assert job.payload["model"] == "claude-opus-4-8"


async def test_enqueue_pm_rejects_an_unknown_mode(desk):
    with pytest.raises(ValueError, match="mode"):
        await actions.enqueue_pm("atlas", "retro", source="system")


async def test_enqueue_pm_when_disabled(desk, monkeypatch):
    monkeypatch.setattr(settings, "desk_enabled", False)
    assert await actions.enqueue_pm("atlas", "respond", source="owner") is None


# ── the queue is unreachable (review finding I3) ────────────────────────────

class _DeadQueue:
    async def lpush(self, *a):
        raise ConnectionError("redis is down")

    rpush = lpush


async def test_a_failed_queue_push_does_not_leave_a_queued_row(desk, monkeypatch):
    # A row left `queued` with no queue entry would count as "a PM job is
    # waiting" forever: every later wake dropped, the desk mute until a restart.
    monkeypatch.setattr(actions, "redis", _DeadQueue())
    with pytest.raises(actions.WakeFailed, match="queue"):
        await actions.enqueue_pm("atlas", "respond", source="owner", front=True)
    job = desk.jobs[-1]
    assert job.status == "cancelled" and "queue" in job.error_message
    assert job.completed_at is not None
    assert await desk.pm_jobs_in_flight("atlas") == []
    assert "pm_wake_owner" not in desk.event_names("atlas")


async def test_an_owner_message_is_kept_when_the_wake_fails(desk, monkeypatch):
    monkeypatch.setattr(actions, "redis", _DeadQueue())
    message = await actions.post_owner_message("atlas", "hello")     # no error to the owner
    assert message.body == "hello" and [m.body for m in desk.messages] == ["hello"]
    assert message.answered_at is None           # the tick will re-wake when the queue is back


async def test_intake_tells_the_owner_when_the_wake_fails(desk, monkeypatch):
    monkeypatch.setattr(actions, "redis", _DeadQueue())
    with pytest.raises(ActionRefused, match="queue"):
        await actions.request_intake("atlas")


# ── post_owner_message ──────────────────────────────────────────────────────

async def test_post_refused_when_disabled(desk, monkeypatch):
    monkeypatch.setattr(settings, "desk_enabled", False)
    with pytest.raises(ActionRefused, match=r"switched off \(DESK_ENABLED=0\)"):
        await actions.post_owner_message("atlas", "hello")
    assert desk.messages == []


@pytest.mark.parametrize("body", ["", "   ", "x" * 8001])
async def test_post_refuses_empty_or_huge(desk, body):
    with pytest.raises(ActionRefused):
        await actions.post_owner_message("atlas", body)
    assert desk.messages == []


async def test_post_to_unknown_desk(desk):
    with pytest.raises(NotFound, match="no desk"):
        await actions.post_owner_message("nope", "hello")


# ── hiring and seeding ──────────────────────────────────────────────────────

async def test_ensure_managers_hires_missing_only(desk):
    hired = await actions.ensure_managers(DESKS)
    assert sorted(hired) == sorted(set(DESKS) - {"atlas", "platform"})
    names = {m.desk_id: m.name for m in desk.managers}
    assert names["sportsbetting"] == "Vig" and names["knowledge"] == "Sage"
    assert names["atlas"] == "Ledger"                    # untouched
    assert await actions.ensure_managers(DESKS) == []    # idempotent
    assert all(m.generation == 1 for m in desk.managers)


async def test_ensure_managers_never_rehires_after_a_firing(desk):
    manager = await desk.current_manager("atlas")
    manager.status = "fired"
    assert "atlas" not in await actions.ensure_managers(DESKS)
    assert await desk.current_manager("atlas") is None


async def test_ensure_seed_cards_idempotent(desk):
    assert await actions.ensure_seed_cards(DESKS) == 3
    assert await actions.ensure_seed_cards(DESKS) == 0
    cards = [i for i in desk.items if i.desk_id == "platform"]
    assert {c.kind for c in cards} == {"owner_action"}
    assert {c.created_by for c in cards} == {"seed"} and {c.source for c in cards} == {"seed"}
    access = next(c for c in cards if c.source_ref.endswith("#S4"))
    assert access.severity == "high" and access.steps and access.why and access.effort


async def test_seed_card_the_owner_closed_is_not_recreated(desk):
    await actions.ensure_seed_cards(DESKS)
    card = next(i for i in desk.items if i.source_ref.endswith("#S4"))
    await actions.item_action(str(card.id), "done")
    assert await actions.ensure_seed_cards(DESKS) == 0
    assert len([i for i in desk.items if i.source_ref.endswith("#S4")]) == 1


# ── item_action ─────────────────────────────────────────────────────────────

async def test_answer_requires_text(desk):
    card = await desk.create_item(
        "atlas", "owner_action",
        {"title": "Close B-0008?", "why": "w", "question": "Close it?", "source_ref": "r"},
        created_by="pm:Ledger")
    with pytest.raises(ActionRefused, match="answer"):
        await actions.item_action(str(card.id), "answer", answer="  ")
    done = await actions.item_action(str(card.id), "answer", answer="Yes, close it.")
    assert done.status == "done" and done.answer == "Yes, close it." and done.closed_at
    # the PM is told, in the chat, and woken at the front of the queue
    assert desk.messages[-1].author == "owner" and desk.messages[-1].item_id == card.id
    assert "Yes, close it." in desk.messages[-1].body
    assert len(await _queue(desk)) == 1
    assert "owner_answer" in desk.event_names("atlas")


async def test_done_wakes_the_pm(desk):
    card = await desk.create_item("atlas", "owner_action", OWNER_ACTION, created_by="pm")
    done = await actions.item_action(str(card.id), "done")
    assert done.status == "done"
    assert desk.messages[-1].body == "Done: Rotate the keys"
    assert len(await _queue(desk)) == 1


async def test_snooze_bounds(desk):
    card = await desk.create_item("atlas", "owner_action", OWNER_ACTION, created_by="pm")
    before = datetime.now(timezone.utc)
    snoozed = await actions.item_action(str(card.id), "snooze")
    assert timedelta(days=2, hours=23) < snoozed.snoozed_until - before < timedelta(days=3, hours=1)
    assert snoozed.status == "open" and await _queue(desk) == []
    await actions.item_action(str(card.id), "snooze", days=30)
    for bad in (0, 31, -1):
        with pytest.raises(ActionRefused, match="1 to 30"):
            await actions.item_action(str(card.id), "snooze", days=bad)


async def test_nudge_posts_a_message_and_wakes(desk):
    request = await desk.create_item("atlas", "request", {"title": "Add a chart"},
                                     created_by="owner")
    await actions.item_action(str(request.id), "nudge")
    assert desk.messages[-1].body == "Nudge: Add a chart — where does this stand?"
    assert desk.messages[-1].item_id == request.id
    assert len(await _queue(desk)) == 1


async def test_cancel_and_reopen(desk):
    request = await desk.create_item("atlas", "request", {"title": "Add a chart"},
                                     created_by="owner")
    cancelled = await actions.item_action(str(request.id), "cancel")
    assert cancelled.status == "cancelled" and cancelled.closed_at
    with pytest.raises(ActionRefused, match="already cancelled"):
        await actions.item_action(str(request.id), "cancel")
    reopened = await actions.item_action(str(request.id), "reopen")
    assert reopened.status == "open" and reopened.closed_at is None
    with pytest.raises(ActionRefused, match="still open"):
        await actions.item_action(str(request.id), "reopen")


@pytest.mark.parametrize("kind, action, allowed", [
    ("owner_action", "answer", True), ("owner_action", "done", True),
    ("owner_action", "snooze", True), ("owner_action", "dismiss", True),
    ("owner_action", "nudge", False), ("owner_action", "cancel", False),
    ("request", "answer", False), ("request", "done", False),
    ("request", "snooze", False), ("request", "dismiss", False),
    ("request", "nudge", True), ("request", "cancel", True),
    ("workstream", "nudge", True), ("workstream", "cancel", False),
    ("workstream", "dismiss", False),
    ("proposal", "dismiss", True), ("proposal", "done", False), ("proposal", "nudge", False),
])
async def test_action_kind_matrix(desk, kind, action, allowed):
    fields = dict(OWNER_ACTION) if kind == "owner_action" else {"title": "T"}
    item = await desk.create_item("atlas", kind, fields, created_by="pm")
    kwargs = {"answer": "ok"} if action == "answer" else {}
    if allowed:
        await actions.item_action(str(item.id), action, **kwargs)
    else:
        with pytest.raises(ActionRefused, match="is not available for"):
            await actions.item_action(str(item.id), action, **kwargs)


async def test_item_action_unknowns(desk):
    with pytest.raises(NotFound):
        await actions.item_action("7f0e2a52-0000-4000-8000-000000000000", "done")
    with pytest.raises(NotFound):
        await actions.item_action("not-a-uuid", "done")
    item = await desk.create_item("atlas", "request", {"title": "T"}, created_by="owner")
    with pytest.raises(ActionRefused, match="unknown action"):
        await actions.item_action(str(item.id), "explode")


async def test_item_action_refused_when_disabled(desk, monkeypatch):
    item = await desk.create_item("atlas", "request", {"title": "T"}, created_by="owner")
    monkeypatch.setattr(settings, "desk_enabled", False)
    with pytest.raises(ActionRefused, match="switched off"):
        await actions.item_action(str(item.id), "cancel")
    assert item.status == "open"


# ── request_intake ──────────────────────────────────────────────────────────

async def test_request_intake(desk):
    job = await actions.request_intake("atlas")
    assert job.payload["desk"]["mode"] == "intake" and "model" not in job.payload
    with pytest.raises(ActionRefused, match="Ledger is already working"):
        await actions.request_intake("atlas")
    with pytest.raises(NotFound):
        await actions.request_intake("nope")
    with pytest.raises(ActionRefused, match="no manager"):
        await actions.request_intake("pickem")


# ── order jobs (phase 2) ────────────────────────────────────────────────────

BRIEF = ("Goal: add a weekly chart to the standings page. Context: the page is "
         "app/web/standings.py. Constraints: no new dependency.")


async def _order(desk, **over):
    request = await desk.create_item("atlas", "request", {
        "title": "A chart of weekly scores", "body": "Can I see each week as a chart?"},
        created_by="owner")
    fields = dict(kind="pm-worker", lane="claude", title="Add the chart", brief=BRIEF,
                  acceptance=["The chart renders for week 9", "pytest is green"],
                  evaluator="pm-evaluate", status="running")
    fields.update(over)
    return request, await desk.create_order("atlas", request.id, fields)


async def test_worker_job_shape(desk):
    request, order = await _order(desk)
    job = await actions.enqueue_order_job(order, role="worker")
    assert job.kind == "pm-worker" and job.status == "queued" and job.created_by == "desk"
    assert job.origin_channel == "system" and job.origin_ref == "desk"
    assert job.payload == {
        "project_slug": "atlas", "isolation": "workspace",
        "session_timeout_seconds": settings.desk_worker_session_s,
        "desk": {"role": "worker", "desk_id": "atlas", "item_id": str(request.id),
                 "order_id": str(order.id), "round": 1}}
    assert job.description.splitlines()[0] == "Work order: Add the chart"
    assert f"Desk-Order: {order.id}" in job.description
    assert "Can I see each week as a chart?" in job.description and BRIEF in job.description
    assert await _queue(desk) == [str(job.id)]                      # the tail of the queue
    stored = await desk.get_order(order.id)
    assert stored.job_id == job.id
    assert stored.job_ids == [{"job": str(job.id), "role": "worker", "round": 1}]
    event = desk.events[-1]
    assert event.event == "order_job_enqueued" and event.job_id == job.id
    assert event.data == {"order_id": str(order.id), "role": "worker", "round": 1}


async def test_a_fix_round_worker_gets_the_findings_and_a_named_model(desk):
    _, order = await _order(desk, round=2, model="claude-opus-5", job_ids=[
        {"job": "11111111-1111-1111-1111-111111111111", "role": "worker", "round": 1}])
    job = await actions.enqueue_order_job(order, role="worker",
                                          findings=["The chart is empty for week 9"])
    assert job.payload["model"] == "claude-opus-5" and job.payload["desk"]["round"] == 2
    assert "Round 2: the evaluator's findings" in job.description
    assert "- The chart is empty for week 9" in job.description
    history = (await desk.get_order(order.id)).job_ids
    assert [(e["role"], e["round"]) for e in history] == [("worker", 1), ("worker", 2)]


async def test_evaluator_job_shape(desk):
    worker_id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    _, order = await _order(desk, status="evaluating", job_id=worker_id, model="claude-opus-5",
                            evidence={"tests": [{"command": "pytest -q", "exit": 0,
                                                 "tail": "412 passed"}],
                                      "base_sha": "abc1234", "denied": 0,
                                      "review_outcome": "LGTM"},
                            job_ids=[{"job": worker_id, "role": "worker", "round": 1}])
    job = await actions.enqueue_order_job(order, role="evaluator")
    assert job.kind == "pm-evaluate" and job.created_by == "desk"
    assert job.payload["desk"]["role"] == "evaluator"
    assert job.payload["desk"]["order_id"] == str(order.id)
    assert "model" not in job.payload            # a judge stays on its own pin
    assert job.description.splitlines()[0] == "Evaluate work order: Add the chart"
    for needed in (f"Job: {worker_id}", "pytest -q", "exit 0", "abc1234", "LGTM"):
        assert needed in job.description
    stored = await desk.get_order(order.id)
    assert stored.eval_job_id == job.id and str(stored.job_id) == worker_id
    assert stored.job_ids[-1] == {"job": str(job.id), "role": "evaluator", "round": 1}


async def test_an_order_job_role_must_be_worker_or_evaluator(desk):
    _, order = await _order(desk)
    with pytest.raises(ValueError, match="role"):
        await actions.enqueue_order_job(order, role="pm")


async def test_a_failed_queue_push_leaves_no_queued_order_job(desk, monkeypatch):
    _, order = await _order(desk)
    monkeypatch.setattr(actions, "redis", _DeadQueue())
    with pytest.raises(actions.WakeFailed, match="queue"):
        await actions.enqueue_order_job(order, role="worker")
    job = desk.jobs[-1]
    assert job.status == "cancelled" and job.completed_at is not None
    stored = await desk.get_order(order.id)
    assert stored.job_id is None and not stored.job_ids       # nothing recorded for a job that never ran
    assert "order_job_enqueued" not in desk.event_names("atlas")


# ── the owner-wake cap and review wakes (phase 2) ───────────────────────────


async def test_a_review_wake_carries_its_triggers(desk):
    job = await actions.enqueue_pm("atlas", "review", source="system",
                                   triggers=[{"item_id": "i1", "why": "orders_passed"}])
    assert job.description == "desk=atlas mode=review — 1 request to check"
    assert job.payload["desk"] == {"role": "pm", "desk_id": "atlas", "mode": "review",
                                   "triggers": [{"item_id": "i1", "why": "orders_passed"}]}
    plain = await actions.enqueue_pm("platform", "respond", source="owner")
    assert "triggers" not in plain.payload["desk"]


async def test_owner_wakes_are_capped_per_day_and_the_message_is_kept(desk, monkeypatch):
    monkeypatch.setattr(settings, "desk_owner_wakes_per_day", 2)
    for n in range(2):
        await actions.post_owner_message("atlas", f"message {n}")
        desk.jobs[-1].status = "completed"               # so the next wake is not "one is queued"
    assert desk.event_names("atlas").count("pm_wake_owner") == 2
    before = len(desk.jobs)
    message = await actions.post_owner_message("atlas", "one more")
    assert len(desk.jobs) == before                       # saved, not woken
    assert message.body == "one more" and message.answered_at is None
    notes = [m.body for m in desk.messages if m.author == "system"]
    assert len(notes) == 1 and "2 times today" in notes[0] and "saved" in notes[0]
    await actions.post_owner_message("atlas", "and another")
    assert len([m for m in desk.messages if m.author == "system"]) == 1   # said once a day
    # another desk has its own count
    assert await actions.enqueue_pm("platform", "respond", source="owner") is not None


# ── deploys: each project's own rule, and the owner's Approve (task 10) ──────


def test_deploy_autonomy_reads_the_projects_manifest(tmp_path, monkeypatch):
    from types import SimpleNamespace as NS
    monkeypatch.setattr(settings, "server_root", tmp_path)
    atlas, platform, knowledge = DESKS["atlas"], DESKS["platform"], DESKS["knowledge"]
    assert actions.deploy_autonomy(knowledge) is None             # no deploy target at all
    assert actions.deploy_autonomy(atlas) == "unknown"            # no manifest to read
    (tmp_path / "projects" / "atlas").mkdir(parents=True)
    (tmp_path / "projects" / "atlas" / "manifest.yml").write_text("name: atlas\n")
    seen = []

    def load(path, autonomy="human-approval", deployable=True):
        seen.append(path)
        return NS(delivery=NS(deployable=deployable, deploy=NS(autonomy=autonomy)))

    monkeypatch.setattr(actions.manifest_registry, "load", load)
    assert actions.deploy_autonomy(atlas) == "human-approval"
    assert seen == [tmp_path / "projects" / "atlas" / "manifest.yml"]
    monkeypatch.setattr(actions.manifest_registry, "load",
                        lambda path: load(path, "gated-auto"))
    assert actions.deploy_autonomy(atlas) == "gated-auto"
    monkeypatch.setattr(actions.manifest_registry, "load",
                        lambda path: load(path, "gated-auto", deployable=False))
    assert actions.deploy_autonomy(atlas) == "not-deployable"

    def broken(path):
        raise ValueError("bad manifest")

    monkeypatch.setattr(actions.manifest_registry, "load", broken)
    assert actions.deploy_autonomy(atlas) == "unknown"            # unreadable = ask the owner
    assert platform.deploy_target is None                          # until milestone 2


async def test_a_deploy_order_job_names_its_target_and_is_not_scoped_to_the_project(desk):
    request, order = await _order(desk, kind="deploy-director", title="Deploy the chart",
                                  brief="Deploy what the first order pushed.",
                                  acceptance=None, evaluator=None)
    job = await actions.enqueue_order_job(order, role="worker")
    assert job.kind == "deploy-director" and job.created_by == "desk"
    assert job.description.splitlines()[0].startswith("atlas — ")  # the director reads this
    assert str(order.id) in job.description
    assert request.title not in job.description            # nothing a manager typed goes in
    assert "project_slug" not in job.payload                       # it runs from the server root
    assert job.payload["desk"]["role"] == "worker"


async def _deploy_card(desk):
    request = await desk.create_item("atlas", "request", {
        "title": "A chart of weekly scores", "body": "please", "status": "needs_owner",
        "blocked_on": "owner", "blocked_reason": "the deploy needs your approval"},
        created_by="owner")
    card = await desk.create_item("atlas", "owner_action", {
        "title": "Approve deploying atlas", "question": "Deploy it?",
        "source_ref": f"desk:deploy:{request.id}", "parent_id": request.id},
        created_by="pm:Ledger")
    return request, card


async def test_approve_enqueues_the_deploy_with_owner_origin_and_closes_the_card(
        desk, monkeypatch):
    request, card = await _deploy_card(desk)
    calls = []

    async def enqueue_job(description, **kwargs):
        calls.append((description, kwargs))
        return desk.add_job(kind=kwargs["kind"], description=description, payload=None,
                            created_by=kwargs["created_by"])

    monkeypatch.setattr(actions, "enqueue_job", enqueue_job)
    updated = await actions.item_action(str(card.id), "approve")
    assert updated.status == "approved"
    (description, kwargs), = calls
    assert description.startswith("atlas — ") and request.title not in description
    assert kwargs["kind"] == "deploy-director"
    assert kwargs["created_by"] == "web"            # the owner's own act, not the Desk's
    assert not kwargs.get("payload")                # no desk payload: an ordinary owner job
    assert request.status == "working" and request.blocked_reason is None
    said = [m.body for m in desk.messages if m.author == "owner"]
    assert said and said[-1].startswith("Approved: deploy atlas")
    event = next(e for e in desk.events if e.event == "owner_approve_deploy")
    assert event.data["target"] == "atlas" and event.job_id is not None


async def test_approve_routes_a_spend_card_and_refuses_everything_else(desk, monkeypatch):
    request = await desk.create_item("atlas", "request", {
        "title": "A chart", "status": "needs_owner"}, created_by="owner")
    spend = await desk.create_item("atlas", "owner_action", {
        "title": "This request has cost $26", "source_ref": f"desk:spend:{request.id}",
        "parent_id": request.id}, created_by="tick")
    updated = await actions.item_action(str(spend.id), "approve")
    assert updated.status == "approved" and request.status == "working"
    plain = await desk.create_item("atlas", "owner_action", dict(OWNER_ACTION),
                                   created_by="pm:Ledger")
    with pytest.raises(ActionRefused, match="nothing to approve"):
        await actions.item_action(str(plain.id), "approve")
    with pytest.raises(ActionRefused, match="not available"):
        await actions.item_action(str(request.id), "approve")
    assert plain.status == "open"


# ── milestone 1 review fixes ────────────────────────────────────────────────


def test_the_desks_own_rule_outranks_the_projects_manifest(tmp_path, monkeypatch):
    # Review F5: a worker can edit a project's manifest. content-forge is
    # marked `approval: owner` in desk.yml, so the manifest cannot loosen it.
    from types import SimpleNamespace as NS
    monkeypatch.setattr(settings, "server_root", tmp_path)
    (tmp_path / "projects" / "content-forge").mkdir(parents=True)
    (tmp_path / "projects" / "content-forge" / "manifest.yml").write_text("name: cf\n")
    monkeypatch.setattr(actions.manifest_registry, "load", lambda path: NS(
        delivery=NS(deployable=True, deploy=NS(autonomy="gated-auto"))))
    assert DESKS["content-forge"].deploy_approval == "owner"
    assert actions.deploy_autonomy(DESKS["content-forge"]) == "human-approval"


async def test_cancelling_a_request_closes_its_approval_cards(desk, monkeypatch):
    # Review M11: the card's only working button was Approve.
    request, card = await _deploy_card(desk)
    spend = await desk.create_item("atlas", "owner_action", {
        "title": "This request has cost $26", "source_ref": f"desk:spend:{request.id}",
        "parent_id": request.id}, created_by="tick")
    other = await desk.create_item("atlas", "owner_action", dict(OWNER_ACTION, parent_id=request.id),
                                   created_by="pm:Ledger")
    await actions.item_action(str(request.id), "cancel")
    assert card.status == "dismissed" and spend.status == "dismissed"
    assert other.status == "open"                       # not an approval card: left alone


@pytest.mark.parametrize("action", ["done", "dismiss"])
async def test_closing_the_manager_health_card_either_way_resumes_the_manager(desk, action):
    manager = await desk.current_manager("atlas")
    manager.status, manager.failed_streak = "paused", 3
    card = await desk.create_item("atlas", "owner_action", {
        "title": "Ledger has failed three times in a row and is paused",
        "source_ref": "desk:pm-health:atlas", "steps": ["look"]}, created_by="tick")
    await actions.item_action(str(card.id), action)
    assert manager.status == "active" and manager.failed_streak == 0


async def test_approve_deploy_is_only_for_a_card_the_desk_raised_for_a_deploy(desk, monkeypatch):
    # Review M15: nothing noticed when this check was removed.
    request = await desk.create_item("atlas", "request", {"title": "A chart"}, created_by="owner")
    calls = []

    async def enqueue_job(description, **kwargs):
        calls.append(description)
        return desk.add_job(kind=kwargs["kind"], description=description, payload=None,
                            created_by=kwargs["created_by"])

    monkeypatch.setattr(actions, "enqueue_job", enqueue_job)
    for fields in ({"title": "Rotate the keys", "source_ref": "ctx:40", "parent_id": request.id},
                   {"title": "Spend", "source_ref": f"desk:spend:{request.id}",
                    "parent_id": request.id},
                   {"title": "No request", "source_ref": f"desk:deploy:{request.id}"}):
        card = await desk.create_item("atlas", "owner_action", fields, created_by="tick")
        with pytest.raises(ActionRefused, match="deploy question"):
            await actions.approve_deploy(str(card.id))
    assert calls == []


async def test_a_worker_is_told_where_the_servers_test_wrapper_is(desk, monkeypatch, tmp_path):
    # Review M16: the path is the SERVER's (production has a space in it), so
    # the worker's brief carries it whole and quoted.
    root = tmp_path / "Application Support" / "ai-server"
    monkeypatch.setattr(settings, "server_root", root)
    request = await desk.create_item("atlas", "request", {"title": "A chart", "status": "working"},
                                     created_by="owner")
    order = await desk.create_order("atlas", request.id, dict(
        kind="pm-worker", lane="claude", title="Add the chart", brief="Add it.",
        acceptance=["it renders"], evaluator="pm-evaluate"))
    job = await actions.enqueue_order_job(order, role="worker")
    assert f'bash "{root}/scripts/desk-test.sh" <command>' in job.description


async def test_a_worker_and_an_evaluator_job_ask_for_an_isolated_clone_themselves(desk):
    # Second review: the roster loader checks a kind's skill once per process;
    # the runner lets a payload TIGHTEN isolation, so the job says it too.
    request = await desk.create_item("atlas", "request", {"title": "A chart", "status": "working"},
                                     created_by="owner")
    order = await desk.create_order("atlas", request.id, dict(
        kind="pm-worker", lane="claude", title="Add the chart", brief="Add it.",
        acceptance=["it renders"], evaluator="pm-evaluate"))
    worker = await actions.enqueue_order_job(order, role="worker")
    evaluator = await actions.enqueue_order_job(order, role="evaluator")
    assert worker.payload["isolation"] == "workspace"
    assert evaluator.payload["isolation"] == "workspace"
    deploy = await desk.create_order("atlas", request.id, dict(
        kind="deploy-director", lane="claude", title="Deploy it", brief="Deploy."))
    director = await actions.enqueue_order_job(deploy, role="worker")
    assert "isolation" not in director.payload        # read-only, runs from the server root


# ── suggestion cards (plan 2026-12-04, task A3): the owner's Approve / Dismiss ─

SUGGESTION = {"title": "Redeploy Atlas onto the code already on master",
              "why": "Production still serves October's code.",
              "plan": ["Open one deploy order for atlas"], "effort": "one deploy"}


async def _suggestion(desk, **over):
    return await desk.create_item("atlas", "proposal", {**SUGGESTION, **over},
                                  created_by="pm:Ledger")


async def test_approving_a_suggestion_tells_the_manager_in_the_owners_voice(desk):
    card = await _suggestion(desk)
    await actions.item_action(str(card.id), "approve")
    assert card.status == "approved"
    said = [m for m in desk.messages if m.author == "owner"]
    assert [m.body for m in said] == [f"Approved suggestion: {SUGGESTION['title']}"]
    assert said[0].item_id == card.id                       # which card the yes is about
    job = desk.jobs[-1]                                     # the manager is woken, at the front
    assert job.kind == "pm" and job.payload["desk"]["mode"] == "respond"
    assert (await _queue(desk))[0] == str(job.id)
    assert [e.event for e in desk.events if e.event == "proposal_approved"] == ["proposal_approved"]


async def test_a_second_approve_changes_nothing(desk):
    card = await _suggestion(desk)
    await actions.item_action(str(card.id), "approve")
    with pytest.raises(ActionRefused, match="already approved"):
        await actions.item_action(str(card.id), "approve")
    assert len([m for m in desk.messages if m.author == "owner"]) == 1
    assert len([j for j in desk.jobs if j.kind == "pm"]) == 1


async def test_a_suggestion_the_manager_withdrew_cannot_be_approved(desk):
    card = await _suggestion(desk, status="dismissed")
    with pytest.raises(ActionRefused, match="already dismissed"):
        await actions.item_action(str(card.id), "approve")
    assert desk.messages == [] and desk.jobs == []


async def test_approve_still_records_the_yes_when_the_manager_cannot_be_woken(desk):
    card = await _suggestion(desk)
    manager = await desk.current_manager("atlas")
    manager.status = "paused"
    await actions.item_action(str(card.id), "approve")
    assert card.status == "approved"
    assert [m.body for m in desk.messages if m.author == "owner"] == [
        f"Approved suggestion: {SUGGESTION['title']}"]      # read at the manager's next wake
    assert [j for j in desk.jobs if j.kind == "pm"] == []


async def test_dismissing_a_suggestion_keeps_the_owners_reason(desk):
    card = await _suggestion(desk)
    await actions.item_action(str(card.id), "dismiss", answer="  Not until the season ends.  ")
    assert card.status == "dismissed" and card.answer == "Not until the season ends."
    event = [e for e in desk.events if e.event == "proposal_dismissed"][-1]
    assert event.data == {"title": SUGGESTION["title"], "note": "Not until the season ends."}
    assert desk.jobs == []                                  # a no costs nothing: nobody is woken
    quiet = await _suggestion(desk, title="Another")
    await actions.item_action(str(quiet.id), "dismiss")     # the reason is optional
    assert quiet.status == "dismissed" and not quiet.answer


async def test_only_approve_and_dismiss_exist_for_a_suggestion(desk):
    card = await _suggestion(desk)
    for action in ("done", "answer", "snooze", "nudge", "cancel", "reopen"):
        with pytest.raises(ActionRefused):
            await actions.item_action(str(card.id), action, answer="x")
    assert card.status == "open"


# ── suggestion cards, task A5: the owner asks a manager to re-sort its board ──


async def test_a_resort_wakes_the_manager_on_its_own_model_with_the_reason(desk):
    job = await actions.request_resort("atlas")
    assert job.kind == "pm" and job.payload["desk"]["mode"] == "respond"
    assert job.payload["desk"]["triggers"] == [{"why": "resort"}]      # shown by desk_brief
    assert "model" not in job.payload                  # judgement work: not the standup model
    assert job.description == "desk=atlas mode=respond — re-sort your board"
    assert [e.event for e in desk.events if e.event == "resort_requested"] == ["resort_requested"]


async def test_a_resort_is_refused_while_the_manager_is_busy_or_paused(desk):
    await actions.request_resort("atlas")
    with pytest.raises(ActionRefused, match="already working"):
        await actions.request_resort("atlas")
    manager = await desk.current_manager("platform")
    manager.status = "paused"
    with pytest.raises(ActionRefused, match="paused"):
        await actions.request_resort("platform")
    with pytest.raises(actions.NotFound):
        await actions.request_resort("no-such-desk")


# ── suggestion cards: the reviewer's must-fixes (approve is ONE guarded step) ─


def _stale(desk, monkeypatch, card, reads=1):
    """Make the next `reads` reads of `card` return it as it is NOW, whatever
    happens to it afterwards: a press whose read lands before another write."""
    from copy import copy
    before = copy(card)
    real = desk.get_item
    left = [reads]

    async def get_item(item_id):
        found = await real(item_id)
        if found is card and left[0] > 0:
            left[0] -= 1
            return copy(before)
        return found

    monkeypatch.setattr(desk, "get_item", get_item)
    return before


async def test_two_approves_that_both_read_the_card_open_make_one_request_line(desk, monkeypatch):
    card = await _suggestion(desk)
    _stale(desk, monkeypatch, card, reads=2)        # both presses read "open"
    await actions.item_action(str(card.id), "approve")
    with pytest.raises(ActionRefused, match="already approved"):
        await actions.item_action(str(card.id), "approve")
    assert len([m for m in desk.messages if m.author == "owner"]) == 1
    assert len([e for e in desk.events if e.event == "proposal_approved"]) == 1
    assert len([j for j in desk.jobs if j.kind == "pm"]) == 1


async def test_a_withdrawal_that_lands_first_is_not_overwritten_by_approve(desk, monkeypatch):
    card = await _suggestion(desk)
    _stale(desk, monkeypatch, card)
    card.status = "dismissed"                       # the manager withdrew it in between
    with pytest.raises(ActionRefused, match="already dismissed"):
        await actions.item_action(str(card.id), "approve")
    assert card.status == "dismissed" and desk.messages == [] and desk.jobs == []


async def test_the_approval_line_is_the_card_as_it_was_approved(desk, monkeypatch):
    # A reword between the read and the write: the line must match the card,
    # or the manager can never turn this approval into a request.
    card = await _suggestion(desk)
    _stale(desk, monkeypatch, card)
    card.title = "Redeploy Atlas, then check the momentum page"
    await actions.item_action(str(card.id), "approve")
    line = [m for m in desk.messages if m.author == "owner"][0]
    assert line.body == rules.proposal_line(card) == (
        "Approved suggestion: Redeploy Atlas, then check the momentum page")


async def test_an_approve_that_cannot_say_its_yes_puts_the_card_back(desk, monkeypatch):
    card = await _suggestion(desk)

    async def broken(*a, **k):
        raise RuntimeError("database went away")

    monkeypatch.setattr(desk, "add_message", broken)
    with pytest.raises(RuntimeError):
        await actions.item_action(str(card.id), "approve")
    assert card.status == "open"                    # approvable again, nothing half-done
    assert [e for e in desk.events if e.event == "proposal_approved"] == []


async def test_approve_on_a_desk_that_no_longer_exists_changes_nothing(desk):
    card = await desk.create_item("ghost", "proposal", dict(SUGGESTION), created_by="pm:Gone")
    with pytest.raises(NotFound):
        await actions.item_action(str(card.id), "approve")
    assert card.status == "open" and desk.messages == []


async def test_approve_reports_whether_the_manager_was_woken(desk):
    card = await _suggestion(desk)
    report: dict = {}
    await actions.item_action(str(card.id), "approve", report=report)
    assert report["manager"] == {"manager": "Ledger", "woken": True, "why_not": None}
    for job in desk.jobs:
        job.status = "completed"
    cap = settings.desk_owner_wakes_per_day
    for _ in range(cap):
        await desk.log_event("atlas", "owner", "pm_wake_owner", data={"mode": "respond"})
    capped = await _suggestion(desk, title="Past the limit")
    report = {}
    await actions.item_action(str(capped.id), "approve", report=report)
    assert report["manager"] == {"manager": "Ledger", "woken": False, "why_not": "limit"}
    assert capped.status == "approved"                  # the yes is stored all the same


async def test_a_resort_at_the_days_wake_limit_says_why(desk, monkeypatch):
    monkeypatch.setattr(settings, "desk_owner_wakes_per_day", 0)
    with pytest.raises(ActionRefused, match="daily limit"):
        await actions.request_resort("atlas")


# ── second real request (2026-12-04): a worker ran out of the 30-minute session ─


async def test_a_worker_gets_the_desks_longer_session_and_is_told_how_long(desk, monkeypatch):
    # The runner's default session is 30 minutes. A real change on Props (clone,
    # virtualenv, a 4-minute suite, the in-session review) was cut off at 30:00
    # with nothing pushed. A job's payload may ask for longer, up to the cap.
    monkeypatch.setattr(settings, "desk_worker_session_s", 4500)
    request = await desk.create_item("atlas", "request", {"title": "A chart", "status": "working"},
                                     created_by="owner")
    order = await desk.create_order("atlas", request.id, dict(
        kind="pm-worker", lane="claude", title="Add the chart", brief="Add it.",
        acceptance=["it renders"], evaluator="pm-evaluate"))
    worker = await actions.enqueue_order_job(order, role="worker")
    assert worker.payload["session_timeout_seconds"] == 4500
    assert "about 75 minutes" in worker.description
    evaluator = await actions.enqueue_order_job(order, role="evaluator")
    assert "session_timeout_seconds" not in evaluator.payload      # a check takes minutes
    deploy = await desk.create_order("atlas", request.id, dict(
        kind="deploy-director", lane="claude", title="Deploy it", brief="Deploy."))
    director = await actions.enqueue_order_job(deploy, role="worker")
    assert "session_timeout_seconds" not in director.payload


async def test_a_second_attempt_is_told_what_happened_to_the_first(desk):
    request = await desk.create_item("atlas", "request", {"title": "A chart", "status": "working"},
                                     created_by="owner")
    order = await desk.create_order("atlas", request.id, dict(
        kind="pm-worker", lane="claude", title="Add the chart", brief="Add it.",
        acceptance=["it renders"], evaluator="pm-evaluate"))
    first = await actions.enqueue_order_job(order, role="worker")
    assert "earlier attempt" not in first.description
    again = await actions.enqueue_order_job(
        order, role="worker", earlier="the worker was stopped from outside (timeout)")
    assert "An earlier attempt at this round did not finish" in again.description
    assert "the worker was stopped from outside (timeout)" in again.description
    assert "git log" in again.description               # look for what it pushed first


# ── the reviewer's "take next" list (second look at the suggestions fixes) ────


async def test_a_wake_error_after_the_line_is_stored_leaves_the_approval_standing(
        desk, monkeypatch):
    # The put-back was for a line that could NOT be stored. It also fired on a
    # fault after the line was in the chat: an open card with a stored yes,
    # and a second press then made a second line and a second request.
    card = await _suggestion(desk)

    async def broken(*a, **k):
        raise RuntimeError("the queue went away")

    monkeypatch.setattr(actions, "enqueue_pm", broken)
    await actions.item_action(str(card.id), "approve")       # the yes stands
    assert card.status == "approved"
    assert len([m for m in desk.messages if m.author == "owner"]) == 1
    with pytest.raises(ActionRefused, match="already approved"):
        await actions.item_action(str(card.id), "approve")
    assert len([m for m in desk.messages if m.author == "owner"]) == 1


async def test_the_approve_report_is_what_the_wake_did_not_what_happens_to_be_running(desk):
    # A manager session still running when Approve is pressed has already read
    # its brief; if the wake itself was refused, "is on it" is not true.
    manager = await desk.current_manager("atlas")
    desk.add_job(kind="pm", status="running", payload={
        "desk": {"role": "pm", "desk_id": "atlas", "mode": "standup"}})
    manager.status = "paused"
    card = await _suggestion(desk)
    report: dict = {}
    await actions.item_action(str(card.id), "approve", report=report)
    assert report["manager"] == {"manager": "Ledger", "woken": False, "why_not": "paused"}
    # … while a job already WAITING in the queue will read the line: on it.
    manager.status = "active"
    desk.add_job(kind="pm", status="queued", payload={
        "desk": {"role": "pm", "desk_id": "atlas", "mode": "standup"}})
    other = await _suggestion(desk, title="Another")
    report = {}
    await actions.item_action(str(other.id), "approve", report=report)
    assert report["manager"] == {"manager": "Ledger", "woken": True, "why_not": None}


@pytest.mark.parametrize("setting, seconds, words", [
    (4500, 4500, "about 75 minutes"), (99999, 5400, "about 90 minutes"),
    (0, 60, "about 1 minute "), (-5, 60, "about 1 minute "),
])
async def test_the_minutes_a_worker_is_told_are_the_minutes_it_gets(
        desk, monkeypatch, setting, seconds, words):
    monkeypatch.setattr(settings, "desk_worker_session_s", setting)
    request = await desk.create_item("atlas", "request", {"title": "A chart", "status": "working"},
                                     created_by="owner")
    order = await desk.create_order("atlas", request.id, dict(
        kind="pm-worker", lane="claude", title="Add the chart", brief="Add it.",
        acceptance=["it renders"], evaluator="pm-evaluate"))
    job = await actions.enqueue_order_job(order, role="worker")
    assert job.payload["session_timeout_seconds"] == seconds and words in job.description


def test_the_desks_session_limits_are_the_runners():
    from src.runner import session
    assert rules.WORKER_SESSION_MAX_S == session.SESSION_TIMEOUT_CAP_SECONDS
    assert rules.WORKER_SESSION_MIN_S == 60


async def test_a_session_already_running_is_not_a_wake(desk, monkeypatch):
    # It has read its brief. With the day's wakes used up no new job is
    # queued, so "is on it" would be false.
    desk.add_job(kind="pm", status="running", payload={
        "desk": {"role": "pm", "desk_id": "atlas", "mode": "standup"}})
    monkeypatch.setattr(settings, "desk_owner_wakes_per_day", 0)
    card = await _suggestion(desk)
    report: dict = {}
    await actions.item_action(str(card.id), "approve", report=report)
    assert report["manager"] == {"manager": "Ledger", "woken": False, "why_not": "limit"}


async def test_a_paused_manager_is_not_on_it_even_with_a_job_waiting(desk):
    manager = await desk.current_manager("atlas")
    desk.add_job(kind="pm", status="queued", payload={
        "desk": {"role": "pm", "desk_id": "atlas", "mode": "standup"}})
    manager.status = "paused"
    card = await _suggestion(desk)
    report: dict = {}
    await actions.item_action(str(card.id), "approve", report=report)
    assert report["manager"] == {"manager": "Ledger", "woken": False, "why_not": "paused"}
