"""agent profiles

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-12-20 18:00:00.000000

Adds tenant-scoped reusable agent profiles (instructions, tool allowlist,
model, budgets, planning/critic defaults) with forced row-level security.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f6a7b8c9d0e1"
down_revision: str | None = "e5f6a7b8c9d0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_profiles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("agent_type", sa.String(length=60), nullable=False),
        sa.Column("instructions", sa.Text(), nullable=True),
        sa.Column("provider", sa.String(length=40), nullable=True),
        sa.Column("model", sa.String(length=160), nullable=True),
        sa.Column("allowed_tools", sa.JSON(), nullable=True),
        sa.Column("max_steps", sa.Integer(), nullable=False),
        sa.Column("max_tokens", sa.Integer(), nullable=False),
        sa.Column("max_cost_usd", sa.Float(), nullable=True),
        sa.Column("planning_enabled", sa.Boolean(), nullable=False),
        sa.Column("critic_enabled", sa.Boolean(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["org_id"], ["orgs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("org_id", "name", name="uq_agent_profile_org_name"),
    )
    op.create_index("ix_agent_profiles_org_id", "agent_profiles", ["org_id"], unique=False)
    op.create_index(
        "ix_agent_profiles_org_enabled", "agent_profiles", ["org_id", "enabled"], unique=False
    )

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute('ALTER TABLE "agent_profiles" ENABLE ROW LEVEL SECURITY')
        op.execute('ALTER TABLE "agent_profiles" FORCE ROW LEVEL SECURITY')
        op.execute(
            """
            CREATE POLICY tenant_isolation ON "agent_profiles"
              USING (
                org_id = nullif(current_setting('telvyn.tenant_id', true), '')::uuid
                OR current_setting('telvyn.system', true) = 'on'
              )
              WITH CHECK (
                org_id = nullif(current_setting('telvyn.tenant_id', true), '')::uuid
                OR current_setting('telvyn.system', true) = 'on'
              )
            """
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute('DROP POLICY IF EXISTS tenant_isolation ON "agent_profiles"')
        op.execute('ALTER TABLE "agent_profiles" DISABLE ROW LEVEL SECURITY')
    op.drop_index("ix_agent_profiles_org_enabled", table_name="agent_profiles")
    op.drop_index("ix_agent_profiles_org_id", table_name="agent_profiles")
    op.drop_table("agent_profiles")
