"""Project Desk phase 2: lookups and two columns for work orders.

Plan: docs/superpowers/plans/2026-12-04-project-desk-phase2.md (Task 2).
Spec: docs/superpowers/specs/2026-12-02-project-desk-design.md §5.6.

Additive only — nothing existing changes shape and nothing is backfilled:

- `desk_work_orders.model`     the model a manager asked for on this order
                               (NULL = the worker skill's own pin)
- `desk_items.spend_ok_usd`    the worker spend the owner last approved for a
                               request (NULL = the default pause applies)
- three indexes on `desk_work_orders`: from a job to its order (`job_id`,
  `eval_job_id`) and a desk's open orders (`desk_id, status`). 009 created
  the table with indexes on `item_id` and `status` only, and the tick asks
  these three questions every minute.

Rollback rule (same as 008 and 009): revert application code by path, never
this file. If the migration itself must go: `alembic downgrade -1` on prod
FIRST, then remove this file and its line from `alembic/applied_history.txt`
in the same commit.

Revision ID: 010
Revises: 009
Create Date: 2026-12-04
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "010"
down_revision = "009"
branch_labels = None
depends_on = None

_INDEXES = (
    ("ix_desk_work_orders_job_id", ["job_id"]),
    ("ix_desk_work_orders_eval_job_id", ["eval_job_id"]),
    ("ix_desk_work_orders_desk_status", ["desk_id", "status"]),
)


def upgrade() -> None:
    op.add_column("desk_work_orders", sa.Column("model", sa.String(64), nullable=True))
    op.add_column("desk_items", sa.Column("spend_ok_usd", sa.Numeric(10, 4), nullable=True))
    for name, columns in _INDEXES:
        op.create_index(name, "desk_work_orders", columns)


def downgrade() -> None:
    for name, _columns in reversed(_INDEXES):
        op.drop_index(name, table_name="desk_work_orders")
    op.drop_column("desk_items", "spend_ok_usd")
    op.drop_column("desk_work_orders", "model")
