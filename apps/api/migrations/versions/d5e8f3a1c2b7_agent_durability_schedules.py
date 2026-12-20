"""agent durability, provider selection, schedules

Revision ID: d5e8f3a1c2b7
Revises: c1e7a4f9b2d6
Create Date: 2026-12-19 15:00:00.000000

Adds durable LangGraph checkpoint tables, recurring/one-shot agent schedules,
provider/model selection and replay linkage on agent runs. New tenant tables
receive the same row-level security policy as every other org_id table.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d5e8f3a1c2b7"
down_revision: str | None = "c1e7a4f9b2d6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _tenant_policy(table: str) -> str:
    return (
        f'CREATE POLICY tenant_isolation ON "{table}" '
        "USING (org_id = nullif(current_setting('telvyn.tenant_id', true), '')::uuid "
        "OR current_setting('telvyn.system', true) = 'on') "
        "WITH CHECK (org_id = nullif(current_setting('telvyn.tenant_id', true), '')::uuid "
        "OR current_setting('telvyn.system', true) = 'on')"
    )


def _enable_rls(table: str) -> None:
    op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
    op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
    op.execute(f'DROP POLICY IF EXISTS tenant_isolation ON "{table}"')
    op.execute(_tenant_policy(table))


def upgrade() -> None:
    # agent_schedules
    op.create_table(
        "agent_schedules",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("agent_type", sa.String(length=60), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("metadata", sa.JSON(), nullable=True),
        sa.Column("provider", sa.String(length=40), nullable=True),
        sa.Column("model", sa.String(length=160), nullable=True),
        sa.Column("max_steps", sa.Integer(), nullable=False),
        sa.Column("max_tokens", sa.Integer(), nullable=False),
        sa.Column("max_cost_usd", sa.Float(), nullable=True),
        sa.Column("requires_approval", sa.Boolean(), nullable=False),
        sa.Column("interval_seconds", sa.Integer(), nullable=True),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "interval_seconds IS NULL OR interval_seconds >= 60",
            name="ck_agent_schedule_interval",
        ),
        sa.ForeignKeyConstraint(["org_id"], ["orgs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_agent_schedules_org_id"), "agent_schedules", ["org_id"], unique=False)
    op.create_index(
        op.f("ix_agent_schedules_workspace_id"), "agent_schedules", ["workspace_id"], unique=False
    )
    op.create_index(
        op.f("ix_agent_schedules_next_run_at"), "agent_schedules", ["next_run_at"], unique=False
    )
    op.create_index(op.f("ix_agent_schedules_enabled"), "agent_schedules", ["enabled"], unique=False)
    op.create_index(
        "ix_agent_schedules_due", "agent_schedules", ["enabled", "next_run_at"], unique=False
    )

    # agent_runs additions. Batch mode keeps SQLite migration round-trips
    # working; PostgreSQL emits the same ALTER TABLE statements.
    with op.batch_alter_table("agent_runs") as batch:
        batch.add_column(sa.Column("provider", sa.String(length=40), nullable=True))
        batch.add_column(sa.Column("model", sa.String(length=160), nullable=True))
        batch.add_column(sa.Column("schedule_id", sa.Uuid(), nullable=True))
        batch.add_column(sa.Column("replay_of_run_id", sa.Uuid(), nullable=True))
        batch.create_foreign_key(
            "fk_agent_runs_schedule_id",
            "agent_schedules",
            ["schedule_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_foreign_key(
            "fk_agent_runs_replay_of_run_id",
            "agent_runs",
            ["replay_of_run_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_index("ix_agent_runs_schedule", ["schedule_id"], unique=False)

    # agent_checkpoints
    op.create_table(
        "agent_checkpoints",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("thread_id", sa.String(length=120), nullable=False),
        sa.Column("checkpoint_ns", sa.String(length=200), nullable=False),
        sa.Column("checkpoint_id", sa.String(length=120), nullable=False),
        sa.Column("parent_checkpoint_id", sa.String(length=120), nullable=True),
        sa.Column("checkpoint_type", sa.String(length=40), nullable=False),
        sa.Column("checkpoint_blob", sa.LargeBinary(), nullable=False),
        sa.Column("metadata_type", sa.String(length=40), nullable=False),
        sa.Column("metadata_blob", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["orgs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "thread_id", "checkpoint_ns", "checkpoint_id", name="uq_agent_checkpoint"
        ),
    )
    op.create_index(op.f("ix_agent_checkpoints_org_id"), "agent_checkpoints", ["org_id"], unique=False)
    op.create_index(
        "ix_agent_checkpoints_thread",
        "agent_checkpoints",
        ["thread_id", "checkpoint_ns", "created_at"],
        unique=False,
    )

    # agent_checkpoint_writes
    op.create_table(
        "agent_checkpoint_writes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("thread_id", sa.String(length=120), nullable=False),
        sa.Column("checkpoint_ns", sa.String(length=200), nullable=False),
        sa.Column("checkpoint_id", sa.String(length=120), nullable=False),
        sa.Column("task_id", sa.String(length=120), nullable=False),
        sa.Column("idx", sa.Integer(), nullable=False),
        sa.Column("channel", sa.String(length=200), nullable=False),
        sa.Column("value_type", sa.String(length=40), nullable=False),
        sa.Column("value_blob", sa.LargeBinary(), nullable=False),
        sa.Column("task_path", sa.String(length=400), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["orgs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "thread_id",
            "checkpoint_ns",
            "checkpoint_id",
            "task_id",
            "idx",
            name="uq_agent_checkpoint_write",
        ),
    )
    op.create_index(
        op.f("ix_agent_checkpoint_writes_org_id"),
        "agent_checkpoint_writes",
        ["org_id"],
        unique=False,
    )
    op.create_index(
        "ix_agent_checkpoint_writes_thread",
        "agent_checkpoint_writes",
        ["thread_id", "checkpoint_id"],
        unique=False,
    )

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for table in ("agent_schedules", "agent_checkpoints", "agent_checkpoint_writes"):
            _enable_rls(table)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for table in ("agent_checkpoint_writes", "agent_checkpoints", "agent_schedules"):
            op.execute(f'ALTER TABLE "{table}" DISABLE ROW LEVEL SECURITY')
            op.execute(f'DROP POLICY IF EXISTS tenant_isolation ON "{table}"')

    op.drop_index("ix_agent_checkpoint_writes_thread", table_name="agent_checkpoint_writes")
    op.drop_index(op.f("ix_agent_checkpoint_writes_org_id"), table_name="agent_checkpoint_writes")
    op.drop_table("agent_checkpoint_writes")

    op.drop_index("ix_agent_checkpoints_thread", table_name="agent_checkpoints")
    op.drop_index(op.f("ix_agent_checkpoints_org_id"), table_name="agent_checkpoints")
    op.drop_table("agent_checkpoints")

    with op.batch_alter_table("agent_runs") as batch:
        batch.drop_index("ix_agent_runs_schedule")
        batch.drop_constraint("fk_agent_runs_replay_of_run_id", type_="foreignkey")
        batch.drop_constraint("fk_agent_runs_schedule_id", type_="foreignkey")
        batch.drop_column("replay_of_run_id")
        batch.drop_column("schedule_id")
        batch.drop_column("model")
        batch.drop_column("provider")

    op.drop_index("ix_agent_schedules_due", table_name="agent_schedules")
    op.drop_index(op.f("ix_agent_schedules_enabled"), table_name="agent_schedules")
    op.drop_index(op.f("ix_agent_schedules_next_run_at"), table_name="agent_schedules")
    op.drop_index(op.f("ix_agent_schedules_workspace_id"), table_name="agent_schedules")
    op.drop_index(op.f("ix_agent_schedules_org_id"), table_name="agent_schedules")
    op.drop_table("agent_schedules")
