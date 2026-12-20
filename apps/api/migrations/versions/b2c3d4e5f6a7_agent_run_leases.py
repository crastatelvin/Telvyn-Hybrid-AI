"""agent run leases, attempts, and retry scheduling

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-12-20 14:00:00.000000

Adds execution lease, heartbeat, attempt, retry, and dispatch tracking columns
to ``agent_runs`` so async workers can claim runs exactly once, renew leases,
retry transient provider failures, and recover stale work after a crash.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b2c3d4e5f6a7"
down_revision: str | None = "a1b2c3d4e5f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("agent_runs") as batch:
        batch.add_column(
            sa.Column("attempt", sa.Integer(), nullable=False, server_default="0")
        )
        batch.add_column(
            sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3")
        )
        batch.add_column(sa.Column("lease_owner", sa.String(length=120), nullable=True))
        batch.add_column(sa.Column("lease_token", sa.Uuid(), nullable=True))
        batch.add_column(sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("queued_at", sa.DateTime(timezone=True), nullable=True))
        batch.create_check_constraint("ck_agent_run_attempt", "attempt >= 0")
        batch.create_check_constraint("ck_agent_run_max_attempts", "max_attempts >= 1")
        batch.create_index(
            "ix_agent_runs_lease", ["status", "lease_expires_at"], unique=False
        )
        batch.create_index(
            "ix_agent_runs_dispatch", ["status", "next_attempt_at"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("agent_runs") as batch:
        batch.drop_index("ix_agent_runs_dispatch")
        batch.drop_index("ix_agent_runs_lease")
        batch.drop_constraint("ck_agent_run_max_attempts", type_="check")
        batch.drop_constraint("ck_agent_run_attempt", type_="check")
        batch.drop_column("queued_at")
        batch.drop_column("next_attempt_at")
        batch.drop_column("heartbeat_at")
        batch.drop_column("lease_expires_at")
        batch.drop_column("lease_token")
        batch.drop_column("lease_owner")
        batch.drop_column("max_attempts")
        batch.drop_column("attempt")
