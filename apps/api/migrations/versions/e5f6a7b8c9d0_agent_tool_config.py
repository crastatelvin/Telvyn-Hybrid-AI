"""agent tool executor configuration

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-12-20 17:00:00.000000

Adds ``agent_tools.config`` so admin-registered custom tools carry the HTTP
executor configuration (endpoint template, method, header templates). Secret
values are never stored in this column: header templates reference names in
``TELVYN_AGENT_TOOL_SECRETS``.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e5f6a7b8c9d0"
down_revision: str | None = "d4e5f6a7b8c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("agent_tools") as batch:
        batch.add_column(sa.Column("config", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("agent_tools") as batch:
        batch.drop_column("config")
