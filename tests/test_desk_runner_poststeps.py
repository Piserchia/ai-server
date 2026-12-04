"""What the runner does AFTER a Project Desk job's session, found on the first
real work order (2026-12-04).

The write-back check looks at the checkout a job is "delivered" from — for a
dev-repo project, the owner's dev folder — and, when that is dirty, starts a
`_writeback` session there to update changelogs. A Desk job never works in
that folder: a manager and an evaluator are read-only, and a worker builds in
a clone that is deleted. One stray untracked file in Props' dev folder gave
all four Desk jobs of one request a `_writeback` child each: four sessions
with write access to a folder none of them had touched.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest


@pytest.fixture
def dirty_checkout(monkeypatch, tmp_path):
    """A checkout the write-back check finds dirty; returns the kinds of the
    jobs it then enqueues."""
    from src.runner import main as runner_main
    enqueued: list[str] = []

    async def resolve_cwd(job, skill):
        return tmp_path

    async def enqueue_job(description, **kwargs):
        enqueued.append(kwargs.get("kind"))
        return SimpleNamespace(id=uuid.uuid4())

    @asynccontextmanager
    async def session_scope():
        async def execute(*a, **k):
            return None
        yield SimpleNamespace(execute=execute)

    monkeypatch.setattr(runner_main.session_mod, "_resolve_cwd", resolve_cwd)
    monkeypatch.setattr(runner_main.writeback, "needs_writeback",
                        lambda cwd: (True, ["duckdb-1.4.4-cp312-cp312-macosx_11_0_arm64.whl"]))
    monkeypatch.setattr(runner_main, "enqueue_job", enqueue_job)
    monkeypatch.setattr(runner_main, "session_scope", session_scope)
    monkeypatch.setattr(runner_main.audit_log, "append", lambda *a, **k: None)
    return enqueued


def _job(kind, created_by, payload):
    return SimpleNamespace(id=uuid.uuid4(), kind=kind, resolved_skill=kind, created_by=created_by,
                           payload=payload, project_id=None)


@pytest.mark.parametrize("kind, desk", [
    ("pm", {"role": "pm", "desk_id": "sportsbetting", "mode": "respond"}),
    ("pm-worker", {"role": "worker", "desk_id": "sportsbetting", "order_id": "o", "round": 1}),
    ("pm-evaluate", {"role": "evaluator", "desk_id": "sportsbetting", "order_id": "o", "round": 1}),
    ("deploy-director", {"role": "worker", "desk_id": "sportsbetting", "order_id": "o", "round": 1}),
])
async def test_a_desk_job_never_starts_a_writeback_session(dirty_checkout, kind, desk):
    from src.runner import main as runner_main
    await runner_main._verify_writeback(_job(kind, "desk", {"desk": desk}), {"summary": "done"})
    assert dirty_checkout == []


async def test_an_ordinary_job_in_the_same_dirty_checkout_still_does(dirty_checkout):
    # The control: without it the test above would pass on a broken fixture.
    from src.runner import main as runner_main
    await runner_main._verify_writeback(_job("project-update", "telegram", {}), {"summary": "x"})
    assert dirty_checkout == ["_writeback"]


async def test_a_desk_payload_from_any_other_creator_is_an_ordinary_job(dirty_checkout):
    # `payload.desk` alone does not make a Desk job (the dispatch tool strips
    # the key, and a forged one must not switch a check off).
    from src.runner import main as runner_main
    forged = _job("project-update", "dispatch-mcp", {"desk": {"role": "worker", "desk_id": "x"}})
    await runner_main._verify_writeback(forged, {"summary": "x"})
    assert dirty_checkout == ["_writeback"]
