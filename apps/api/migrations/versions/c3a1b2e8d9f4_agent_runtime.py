"""agent runtime

Revision ID: c3a1b2e8d9f4
Revises: 8f5c92c9c8fb
Create Date: 2026-12-18 17:30:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c3a1b2e8d9f4"
down_revision: str | None = "8f5c92c9c8fb"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # agent_runs
    op.create_table(
        "agent_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("agent_type", sa.String(length=60), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("metadata", sa.JSON(), nullable=True),
        sa.Column("state", sa.JSON(), nullable=True),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("max_steps", sa.Integer(), nullable=False),
        sa.Column("max_tokens", sa.Integer(), nullable=False),
        sa.Column("max_cost_usd", sa.Float(), nullable=True),
        sa.Column("requires_approval", sa.Boolean(), nullable=False),
        sa.Column("approval_action", sa.String(length=20), nullable=True),
        sa.Column("approval_actor_id", sa.Uuid(), nullable=True),
        sa.Column("approval_reason", sa.Text(), nullable=True),
        sa.Column("approval_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("step_count", sa.Integer(), nullable=False),
        sa.Column("tokens_used", sa.Integer(), nullable=False),
        sa.Column("cost_usd", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["approval_actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["org_id"], ["orgs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_agent_runs_org_id"), "agent_runs", ["org_id"], unique=False)
    op.create_index(op.f("ix_agent_runs_workspace_id"), "agent_runs", ["workspace_id"], unique=False)
    op.create_index(op.f("ix_agent_runs_conversation_id"), "agent_runs", ["conversation_id"], unique=False)
    op.create_index(op.f("ix_agent_runs_user_id"), "agent_runs", ["user_id"], unique=False)
    op.create_index(op.f("ix_agent_runs_agent_type"), "agent_runs", ["agent_type"], unique=False)
    op.create_index(op.f("ix_agent_runs_status"), "agent_runs", ["status"], unique=False)
    op.create_index(op.f("ix_agent_runs_created_at"), "agent_runs", ["created_at"], unique=False)
    op.create_index("ix_agent_runs_workspace_status", "agent_runs", ["workspace_id", "status"], unique=False)

    # agent_steps
    op.create_table(
        "agent_steps",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("step_number", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("input", sa.JSON(), nullable=True),
        sa.Column("output", sa.JSON(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("tokens_used", sa.Integer(), nullable=False),
        sa.Column("cost_usd", sa.Float(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["org_id"], ["orgs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["agent_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_agent_steps_org_id"), "agent_steps", ["org_id"], unique=False)
    op.create_index(op.f("ix_agent_steps_run_id"), "agent_steps", ["run_id"], unique=False)
    op.create_index(op.f("ix_agent_steps_step_number"), "agent_steps", ["step_number"], unique=False)
    op.create_index(op.f("ix_agent_steps_kind"), "agent_steps", ["kind"], unique=False)
    op.create_index(op.f("ix_agent_steps_status"), "agent_steps", ["status"], unique=False)
    op.create_index("ix_agent_steps_run_number", "agent_steps", ["run_id", "step_number"], unique=False)

    # agent_approvals
    op.create_table(
        "agent_approvals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("step_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("tool_name", sa.String(length=120), nullable=True),
        sa.Column("tool_args", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["org_id"], ["orgs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["agent_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["step_id"], ["agent_steps.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_agent_approvals_org_id"), "agent_approvals", ["org_id"], unique=False)
    op.create_index(op.f("ix_agent_approvals_run_id"), "agent_approvals", ["run_id"], unique=False)
    op.create_index(op.f("ix_agent_approvals_step_id"), "agent_approvals", ["step_id"], unique=False)
    op.create_index(op.f("ix_agent_approvals_action"), "agent_approvals", ["action"], unique=False)
    op.create_index("ix_agent_approvals_run_status", "agent_approvals", ["run_id", "action"], unique=False)

    # agent_tools
    op.create_table(
        "agent_tools",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("label", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(length=30), nullable=False),
        sa.Column("risk", sa.String(length=20), nullable=False),
        sa.Column("requires_approval", sa.Boolean(), nullable=False),
        sa.Column("allowed_roles", sa.JSON(), nullable=False),
        sa.Column("allowed_workspaces", sa.JSON(), nullable=True),
        sa.Column("config_schema", sa.JSON(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["org_id"], ["orgs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("org_id", "name", name="uq_agent_tool_org_name"),
    )
    op.create_index(op.f("ix_agent_tools_org_id"), "agent_tools", ["org_id"], unique=False)
    op.create_index(op.f("ix_agent_tools_name"), "agent_tools", ["name"], unique=False)
    op.create_index(op.f("ix_agent_tools_kind"), "agent_tools", ["kind"], unique=False)
    op.create_index(op.f("ix_agent_tools_risk"), "agent_tools", ["risk"], unique=False)
    op.create_index(op.f("ix_agent_tools_enabled"), "agent_tools", ["enabled"], unique=False)

    # agent_tool_invocations
    op.create_table(
        "agent_tool_invocations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("step_id", sa.Uuid(), nullable=False),
        sa.Column("tool_name", sa.String(length=120), nullable=False),
        sa.Column("tool_args", sa.JSON(), nullable=True),
        sa.Column("tool_result", sa.JSON(), nullable=True),
        sa.Column("approved", sa.Boolean(), nullable=False),
        sa.Column("approval_id", sa.Uuid(), nullable=True),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["approval_id"], ["agent_approvals.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["org_id"], ["orgs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["agent_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["step_id"], ["agent_steps.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_agent_tool_invocations_org_id"), "agent_tool_invocations", ["org_id"], unique=False)
    op.create_index(op.f("ix_agent_tool_invocations_run_id"), "agent_tool_invocations", ["run_id"], unique=False)
    op.create_index(op.f("ix_agent_tool_invocations_step_id"), "agent_tool_invocations", ["step_id"], unique=False)
    op.create_index(op.f("ix_agent_tool_invocations_tool_name"), "agent_tool_invocations", ["tool_name"], unique=False)
    op.create_index(
        op.f("ix_agent_tool_invocations_approval_id"),
        "agent_tool_invocations",
        ["approval_id"],
        unique=False,
    )
    op.create_index("ix_tool_invocations_run_step", "agent_tool_invocations", ["run_id", "step_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_tool_invocations_run_step", table_name="agent_tool_invocations")
    op.drop_index(op.f("ix_agent_tool_invocations_approval_id"), table_name="agent_tool_invocations")
    op.drop_index(op.f("ix_agent_tool_invocations_tool_name"), table_name="agent_tool_invocations")
    op.drop_index(op.f("ix_agent_tool_invocations_step_id"), table_name="agent_tool_invocations")
    op.drop_index(op.f("ix_agent_tool_invocations_run_id"), table_name="agent_tool_invocations")
    op.drop_index(op.f("ix_agent_tool_invocations_org_id"), table_name="agent_tool_invocations")
    op.drop_table("agent_tool_invocations")

    op.drop_index(op.f("ix_agent_tools_enabled"), table_name="agent_tools")
    op.drop_index(op.f("ix_agent_tools_risk"), table_name="agent_tools")
    op.drop_index(op.f("ix_agent_tools_kind"), table_name="agent_tools")
    op.drop_index(op.f("ix_agent_tools_name"), table_name="agent_tools")
    op.drop_index(op.f("ix_agent_tools_org_id"), table_name="agent_tools")
    op.drop_table("agent_tools")

    op.drop_index("ix_agent_approvals_run_status", table_name="agent_approvals")
    op.drop_index(op.f("ix_agent_approvals_action"), table_name="agent_approvals")
    op.drop_index(op.f("ix_agent_approvals_step_id"), table_name="agent_approvals")
    op.drop_index(op.f("ix_agent_approvals_run_id"), table_name="agent_approvals")
    op.drop_index(op.f("ix_agent_approvals_org_id"), table_name="agent_approvals")
    op.drop_table("agent_approvals")

    op.drop_index("ix_agent_steps_run_number", table_name="agent_steps")
    op.drop_index(op.f("ix_agent_steps_status"), table_name="agent_steps")
    op.drop_index(op.f("ix_agent_steps_kind"), table_name="agent_steps")
    op.drop_index(op.f("ix_agent_steps_step_number"), table_name="agent_steps")
    op.drop_index(op.f("ix_agent_steps_run_id"), table_name="agent_steps")
    op.drop_index(op.f("ix_agent_steps_org_id"), table_name="agent_steps")
    op.drop_table("agent_steps")

    op.drop_index("ix_agent_runs_workspace_status", table_name="agent_runs")
    op.drop_index(op.f("ix_agent_runs_created_at"), table_name="agent_runs")
    op.drop_index(op.f("ix_agent_runs_status"), table_name="agent_runs")
    op.drop_index(op.f("ix_agent_runs_agent_type"), table_name="agent_runs")
    op.drop_index(op.f("ix_agent_runs_user_id"), table_name="agent_runs")
    op.drop_index(op.f("ix_agent_runs_conversation_id"), table_name="agent_runs")
    op.drop_index(op.f("ix_agent_runs_workspace_id"), table_name="agent_runs")
    op.drop_index(op.f("ix_agent_runs_org_id"), table_name="agent_runs")
    op.drop_table("agent_runs")