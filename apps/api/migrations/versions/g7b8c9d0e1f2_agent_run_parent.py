"""agent run parent linkage

Revision ID: g7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-12-20 19:00:00.000000

Adds ``agent_runs.parent_run_id`` so a run spawned by a parent run's
``delegate_task`` tool is linked for inspection and excluded from
organization-level spend aggregation (its cost is already accounted in the
parent run's budget).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "g7b8c9d0e1f2"
down_revision: str | None = "f6a7b8c9d0e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("agent_runs") as batch:
        batch.add_column(sa.Column("parent_run_id", sa.Uuid(), nullable=True))
        batch.create_index(
            "ix_agent_runs_parent_run_id", ["parent_run_id"], unique=False
        )
        batch.create_foreign_key(
            "fk_agent_runs_parent_run_id",
            "agent_runs",
            ["parent_run_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("agent_runs") as batch:
        batch.drop_constraint("fk_agent_runs_parent_run_id", type_="foreignkey")
        batch.drop_index("ix_agent_runs_parent_run_id")
        batch.drop_column("parent_run_id")
