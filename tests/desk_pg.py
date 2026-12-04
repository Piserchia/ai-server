"""Opt-in Postgres fixture for the Project Desk store.

The default suite never opens a database (tests/conftest.py dead-ends the
DSN). With `AI_SERVER_RUN_DB_TESTS=1` these fixtures create a THROWAWAY
database beside whatever `POSTGRES_DSN` names, run the real alembic chain
into it, hand the store a session factory bound to it, and drop it afterwards.

The database name is derived, never taken from the environment as-is, and the
fixture refuses to touch anything that does not start with
`aiserver_desk_test_`.
"""

from __future__ import annotations

import os
import subprocess
import uuid
from urllib.parse import urlparse

import pytest

PREFIX = "aiserver_desk_test_"
TRUNCATE = ("TRUNCATE desk_events, desk_commits, desk_lessons, desk_messages, "
            "desk_deliveries, desk_work_orders, desk_items, desk_managers, jobs CASCADE")


def enabled() -> bool:
    return os.environ.get("AI_SERVER_RUN_DB_TESTS") == "1"


def throwaway_dsn(base_dsn: str, name: str) -> str:
    if not name.startswith(PREFIX):
        raise RuntimeError(f"refusing to use database {name!r}: not a {PREFIX}* name")
    prefix, _, _old = base_dsn.rpartition("/")
    return f"{prefix}/{name}"


@pytest.fixture(scope="module")
def pg_dsn():
    """A migrated throwaway database for one test module (sync: alembic's env
    runs its own event loop)."""
    if not enabled():
        pytest.skip("opt-in: set AI_SERVER_RUN_DB_TESTS=1 (needs local Postgres)")
    from alembic import command
    from src.config import settings
    from tests.test_migrations import _alembic_config

    base = os.environ["POSTGRES_DSN"]
    name = f"{PREFIX}{uuid.uuid4().hex[:8]}"
    dsn = throwaway_dsn(base, name)
    owner = urlparse(base).username
    created = subprocess.run(
        ["createdb"] + (["-O", owner] if owner else []) + [name],
        capture_output=True, text=True)
    if created.returncode != 0:
        pytest.skip(f"could not createdb (Postgres/permissions?): {created.stderr[:200]}")
    mp = pytest.MonkeyPatch()
    try:
        mp.setattr(settings, "postgres_dsn", dsn)
        command.upgrade(_alembic_config(), "head")
        yield dsn
    finally:
        mp.undo()
        assert name.startswith(PREFIX)
        subprocess.run(["dropdb", "--if-exists", name], capture_output=True)


@pytest.fixture
async def pg_ledger(pg_dsn, monkeypatch):
    """An empty ledger: `src.desk.store.async_session` bound to the throwaway
    database, every desk table and `jobs` truncated first."""
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from src.desk import store

    assert urlparse(pg_dsn).path.lstrip("/").startswith(PREFIX)
    engine = create_async_engine(pg_dsn)
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with factory() as s:
        await s.execute(text(TRUNCATE))
        await s.commit()
    monkeypatch.setattr(store, "async_session", factory)
    try:
        yield factory
    finally:
        await engine.dispose()
