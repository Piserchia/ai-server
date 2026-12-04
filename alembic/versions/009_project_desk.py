"""Project Desk ledger: eight `desk_*` tables.

Plan: docs/superpowers/plans/2026-12-02-project-desk-phase1.md (Task 1).
Spec: docs/superpowers/specs/2026-12-02-project-desk-design.md §5.3.

Additive only — eight NEW tables, no change to any existing table, no
backfill. The tables Phase 2 (work orders) and Phase 3 (lessons) need are
created here too, so those phases ship no migration.

- desk_managers    one row per project-manager generation per desk
- desk_items       requests, workstreams, owner actions and proposals (one table)
- desk_work_orders worker → evaluator units under a request (Phase 2)
- desk_deliveries  what shipped and why, with evidence
- desk_messages    the owner ↔ PM chat per desk
- desk_lessons     what a PM learned (Phase 3)
- desk_commits     git history ingested by the collector
- desk_events      append-only record of every ledger write

Desk ids are config keys from the repo-root `desk.yml`, not foreign keys:
a desk can cover several projects, or none (`platform`).

Rollback rule (same as 008): revert application code by path, never this
file. If the migration itself must go: `alembic downgrade -1` on prod FIRST,
then remove this file and its line from `alembic/applied_history.txt` in the
same commit.

Revision ID: 009
Revises: 008
Create Date: 2026-12-02
"""
from __future__ import annotations
from typing import Sequence, Union
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "009"
down_revision: Union[str, None] = "008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_OPEN_ITEM = "source_ref IS NOT NULL AND status NOT IN ('closed','cancelled','done','dismissed','approved')"
_CURRENT_PM = "status IN ('active','paused')"
_UNANSWERED = "author = 'owner' AND answered_at IS NULL"
_HAS_DEDUPE = "dedupe_key IS NOT NULL"


def _uuid() -> UUID:
    return UUID(as_uuid=True)


def _json():
    # JSONB on Postgres; plain JSON on the SQLite test harness.
    return JSONB().with_variant(sa.JSON(), "sqlite")


def _ts(name: str, *, nullable: bool = True, default_now: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable,
                     server_default=sa.func.now() if default_now else None)


def _partial(name: str, table: str, cols: list[str], where: str, *, unique: bool) -> None:
    op.create_index(name, table, cols, unique=unique,
                    postgresql_where=sa.text(where), sqlite_where=sa.text(where))


def upgrade() -> None:
    op.create_table(
        "desk_managers",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("desk_id", sa.String(32), nullable=False),
        sa.Column("name", sa.String(48), nullable=False),
        sa.Column("persona", sa.Text, nullable=False),
        sa.Column("generation", sa.Integer, nullable=False, server_default="1"),
        sa.Column("model", sa.String(64), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("brief", sa.Text, nullable=True),
        sa.Column("playbook", sa.Text, nullable=True),
        _ts("hired_at", nullable=False, default_now=True),
        _ts("fired_at"),
        sa.Column("fire_reason", sa.Text, nullable=True),
        _ts("last_intake_at"),
        _ts("last_standup_at"),
        _ts("last_retro_at"),
        sa.Column("failed_streak", sa.SmallInteger, nullable=False, server_default="0"),
    )
    op.create_index("ix_desk_managers_desk_id", "desk_managers", ["desk_id"])
    _partial("uq_desk_managers_current", "desk_managers", ["desk_id"], _CURRENT_PM, unique=True)

    op.create_table(
        "desk_items",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("desk_id", sa.String(32), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text, nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("blocked_on", sa.String(16), nullable=True),
        sa.Column("blocked_reason", sa.Text, nullable=True),
        sa.Column("acceptance", _json(), nullable=True),
        sa.Column("plan", _json(), nullable=True),
        sa.Column("steps", _json(), nullable=True),
        sa.Column("question", sa.Text, nullable=True),
        sa.Column("answer", sa.Text, nullable=True),
        sa.Column("why", sa.Text, nullable=True),
        sa.Column("unblocks", sa.Text, nullable=True),
        sa.Column("effort", sa.String(32), nullable=True),
        sa.Column("severity", sa.String(8), nullable=False, server_default="normal"),
        sa.Column("source", sa.String(16), nullable=False, server_default="pm"),
        sa.Column("source_ref", sa.String(255), nullable=True),
        sa.Column("parent_id", _uuid(),
                  sa.ForeignKey("desk_items.id", ondelete="SET NULL"), nullable=True),
        sa.Column("check_note", sa.Text, nullable=True),
        _ts("checked_at"),
        sa.Column("unproductive_wakes", sa.SmallInteger, nullable=False, server_default="0"),
        _ts("next_wake_at"),
        _ts("snoozed_until"),
        _ts("as_of", nullable=False, default_now=True),
        sa.Column("created_by", sa.String(48), nullable=False, server_default="pm"),
        _ts("created_at", nullable=False, default_now=True),
        _ts("updated_at", nullable=False, default_now=True),
        _ts("closed_at"),
    )
    op.create_index("ix_desk_items_desk_id", "desk_items", ["desk_id"])
    op.create_index("ix_desk_items_status", "desk_items", ["status"])
    _partial("uq_desk_items_open_source", "desk_items", ["desk_id", "source_ref"],
             _OPEN_ITEM, unique=True)

    op.create_table(
        "desk_work_orders",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("item_id", _uuid(),
                  sa.ForeignKey("desk_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("desk_id", sa.String(32), nullable=False),
        sa.Column("kind", sa.String(64), nullable=False),
        sa.Column("lane", sa.String(16), nullable=False, server_default="claude"),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("brief", sa.Text, nullable=False),
        sa.Column("acceptance", _json(), nullable=True),
        sa.Column("evaluator", sa.String(64), nullable=True),
        sa.Column("eval_focus", sa.String(16), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="queued"),
        sa.Column("round", sa.SmallInteger, nullable=False, server_default="1"),
        sa.Column("max_rounds", sa.SmallInteger, nullable=False, server_default="2"),
        sa.Column("job_id", _uuid(), nullable=True),
        sa.Column("eval_job_id", _uuid(), nullable=True),
        sa.Column("job_ids", _json(), nullable=True),
        sa.Column("verdict", sa.String(16), nullable=True),
        sa.Column("findings", _json(), nullable=True),
        sa.Column("evidence", _json(), nullable=True),
        sa.Column("depends_on", _json(), nullable=True),
        sa.Column("cost_usd_list", sa.Numeric(10, 4), nullable=True),
        _ts("created_at", nullable=False, default_now=True),
        _ts("updated_at", nullable=False, default_now=True),
        _ts("finished_at"),
    )
    op.create_index("ix_desk_work_orders_item_id", "desk_work_orders", ["item_id"])
    op.create_index("ix_desk_work_orders_status", "desk_work_orders", ["status"])

    op.create_table(
        "desk_deliveries",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("desk_id", sa.String(32), nullable=False),
        sa.Column("item_id", _uuid(),
                  sa.ForeignKey("desk_items.id", ondelete="SET NULL"), nullable=True),
        sa.Column("what", sa.Text, nullable=False),
        sa.Column("why", sa.Text, nullable=False),
        sa.Column("why_source", sa.String(255), nullable=False),
        sa.Column("evidence", _json(), nullable=True),
        sa.Column("lanes", _json(), nullable=True),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("live", sa.Boolean, nullable=True),
        sa.Column("cost_usd_list", sa.Numeric(10, 4), nullable=True),
        sa.Column("feedback", sa.SmallInteger, nullable=True),
        sa.Column("feedback_note", sa.Text, nullable=True),
        _ts("feedback_at"),
        sa.Column("dedupe_key", sa.String(96), nullable=True),
        _ts("delivered_at", nullable=False),
        _ts("created_at", nullable=False, default_now=True),
    )
    op.create_index("ix_desk_deliveries_desk_id", "desk_deliveries", ["desk_id"])
    _partial("uq_desk_deliveries_dedupe", "desk_deliveries", ["desk_id", "dedupe_key"],
             _HAS_DEDUPE, unique=True)

    op.create_table(
        "desk_messages",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("desk_id", sa.String(32), nullable=False),
        sa.Column("author", sa.String(8), nullable=False),
        sa.Column("manager_id", _uuid(), nullable=True),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("item_id", _uuid(), nullable=True),
        sa.Column("job_id", _uuid(), nullable=True),
        _ts("answered_at"),
        sa.Column("wake_attempts", sa.SmallInteger, nullable=False, server_default="0"),
        _ts("created_at", nullable=False, default_now=True),
    )
    op.create_index("ix_desk_messages_desk_id", "desk_messages", ["desk_id"])
    op.create_index("ix_desk_messages_created_at", "desk_messages", ["created_at"])
    _partial("ix_desk_messages_unanswered", "desk_messages", ["desk_id", "created_at"],
             _UNANSWERED, unique=False)

    op.create_table(
        "desk_lessons",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("desk_id", sa.String(32), nullable=False),
        sa.Column("manager_id", _uuid(), nullable=True),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("trigger", sa.String(24), nullable=False),
        sa.Column("pinned", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("item_id", _uuid(), nullable=True),
        _ts("created_at", nullable=False, default_now=True),
    )
    op.create_index("ix_desk_lessons_desk_id", "desk_lessons", ["desk_id"])

    op.create_table(
        "desk_commits",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("desk_id", sa.String(32), nullable=False),
        sa.Column("repo", sa.String(64), nullable=False),
        sa.Column("sha", sa.String(40), nullable=False),
        sa.Column("author", sa.String(120), nullable=True),
        sa.Column("subject", sa.Text, nullable=False),
        sa.Column("body", sa.Text, nullable=True),
        _ts("committed_at", nullable=False),
        sa.Column("job_id", _uuid(), nullable=True),
        sa.Column("order_id", _uuid(), nullable=True),
        _ts("created_at", nullable=False, default_now=True),
    )
    op.create_index("ix_desk_commits_desk_id", "desk_commits", ["desk_id"])
    op.create_index("ix_desk_commits_committed_at", "desk_commits", ["committed_at"])
    op.create_index("uq_desk_commits_repo_sha", "desk_commits", ["repo", "sha"], unique=True)

    op.create_table(
        "desk_events",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("desk_id", sa.String(32), nullable=True),
        sa.Column("actor", sa.String(48), nullable=False),
        sa.Column("event", sa.String(48), nullable=False),
        sa.Column("item_id", _uuid(), nullable=True),
        sa.Column("order_id", _uuid(), nullable=True),
        sa.Column("job_id", _uuid(), nullable=True),
        sa.Column("data", _json(), nullable=True),
        _ts("created_at", nullable=False, default_now=True),
    )
    op.create_index("ix_desk_events_desk_id", "desk_events", ["desk_id"])
    op.create_index("ix_desk_events_created_at", "desk_events", ["created_at"])


def downgrade() -> None:
    # Dropping a table drops its indexes; reverse creation order so the two
    # tables that reference desk_items go first.
    for table in ("desk_events", "desk_commits", "desk_lessons", "desk_messages",
                  "desk_deliveries", "desk_work_orders", "desk_items", "desk_managers"):
        op.drop_table(table)
