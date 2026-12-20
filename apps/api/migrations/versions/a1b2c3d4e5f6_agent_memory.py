"""agent memories

Revision ID: a1b2c3d4e5f6
Revises: f4a7c2e9b1d3
Create Date: 2026-12-20 13:00:00.000000

Adds tenant-scoped agent memories (user, workspace, and conversation summary)
with TTL support and row-level security.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1b2c3d4e5f6"
down_revision: str | None = "f4a7c2e9b1d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_memories",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("graph_entity_id", sa.Uuid(), nullable=True),
        sa.Column("scope", sa.String(length=20), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("key", sa.String(length=160), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "scope IN ('user','workspace','conversation')",
            name="ck_agent_memory_scope",
        ),
        sa.CheckConstraint(
            "kind IN ('fact','preference','summary','entity')",
            name="ck_agent_memory_kind",
        ),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["graph_entity_id"], ["graph_entities.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["org_id"], ["orgs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["agent_runs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_memories_org", "agent_memories", ["org_id"], unique=False)
    op.create_index(
        "ix_agent_memories_workspace", "agent_memories", ["workspace_id"], unique=False
    )
    op.create_index("ix_agent_memories_user", "agent_memories", ["user_id"], unique=False)
    op.create_index(
        "ix_agent_memories_conversation", "agent_memories", ["conversation_id"], unique=False
    )
    op.create_index(
        "ix_agent_memories_graph_entity", "agent_memories", ["graph_entity_id"], unique=False
    )
    op.create_index(
        "ix_agent_memories_expires_at", "agent_memories", ["expires_at"], unique=False
    )
    op.create_index(
        "ix_agent_memories_scope",
        "agent_memories",
        ["org_id", "workspace_id", "scope", "user_id"],
        unique=False,
    )

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute('ALTER TABLE "agent_memories" ENABLE ROW LEVEL SECURITY')
        op.execute('ALTER TABLE "agent_memories" FORCE ROW LEVEL SECURITY')
        op.execute(
            """
            CREATE POLICY tenant_isolation ON "agent_memories"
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
        op.execute('DROP POLICY IF EXISTS tenant_isolation ON "agent_memories"')
        op.execute('ALTER TABLE "agent_memories" DISABLE ROW LEVEL SECURITY')
    op.drop_index("ix_agent_memories_scope", table_name="agent_memories")
    op.drop_index("ix_agent_memories_expires_at", table_name="agent_memories")
    op.drop_index("ix_agent_memories_graph_entity", table_name="agent_memories")
    op.drop_index("ix_agent_memories_conversation", table_name="agent_memories")
    op.drop_index("ix_agent_memories_user", table_name="agent_memories")
    op.drop_index("ix_agent_memories_workspace", table_name="agent_memories")
    op.drop_index("ix_agent_memories_org", table_name="agent_memories")
    op.drop_table("agent_memories")
