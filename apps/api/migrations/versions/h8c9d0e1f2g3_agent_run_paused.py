"""agent run paused status

Revision ID: h8c9d0e1f2g3
Revises: g7b8c9d0e1f2
Create Date: 2026-12-20 20:00:00.000000

Adds ``paused`` to the agent run status check so a human can pause a run
between super-steps and continue it later.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "h8c9d0e1f2g3"
down_revision: str | None = "g7b8c9d0e1f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUS = (
    "status IN ('pending','running','waiting_approval','approved','rejected',"
    "'completed','budget_exhausted','failed','cancelled','paused')"
)


def upgrade() -> None:
    with op.batch_alter_table("agent_runs") as batch:
        batch.drop_constraint("ck_agent_run_status", type_="check")
        batch.create_check_constraint("ck_agent_run_status", _STATUS)


def downgrade() -> None:
    with op.batch_alter_table("agent_runs") as batch:
        batch.drop_constraint("ck_agent_run_status", type_="check")
        batch.create_check_constraint(
            "ck_agent_run_status",
            "status IN ('pending','running','waiting_approval','approved','rejected',"
            "'completed','budget_exhausted','failed','cancelled')",
        )
