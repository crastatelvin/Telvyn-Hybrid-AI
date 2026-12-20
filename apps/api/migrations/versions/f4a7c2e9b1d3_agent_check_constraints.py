"""agent check constraints including budget_exhausted

Revision ID: f4a7c2e9b1d3
Revises: d5e8f3a1c2b7
Create Date: 2026-12-20 12:00:00.000000

Adds the agent status/kind/risk check constraints declared on the SQLAlchemy
models to databases migrated from earlier revisions, and includes the
``budget_exhausted`` run status.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "f4a7c2e9b1d3"
down_revision: str | None = "d5e8f3a1c2b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_RUN_STATUS = (
    "status IN ('pending','running','waiting_approval','approved','rejected',"
    "'completed','budget_exhausted','failed','cancelled')"
)
_STEP_KIND = "kind IN ('llm','tool','approval','system')"
_STEP_STATUS = "status IN ('pending','running','completed','failed','skipped')"
_APPROVAL_ACTION = "action IN ('pending','allow','deny')"
_TOOL_RISK = "risk IN ('low','medium','high','critical')"


def upgrade() -> None:
    with op.batch_alter_table("agent_runs") as batch:
        batch.create_check_constraint("ck_agent_run_status", _RUN_STATUS)
    with op.batch_alter_table("agent_steps") as batch:
        batch.create_check_constraint("ck_agent_step_kind", _STEP_KIND)
        batch.create_check_constraint("ck_agent_step_status", _STEP_STATUS)
    with op.batch_alter_table("agent_approvals") as batch:
        batch.create_check_constraint("ck_agent_approval_action", _APPROVAL_ACTION)
    with op.batch_alter_table("agent_tools") as batch:
        batch.create_check_constraint("ck_agent_tool_risk", _TOOL_RISK)


def downgrade() -> None:
    with op.batch_alter_table("agent_tools") as batch:
        batch.drop_constraint("ck_agent_tool_risk", type_="check")
    with op.batch_alter_table("agent_approvals") as batch:
        batch.drop_constraint("ck_agent_approval_action", type_="check")
    with op.batch_alter_table("agent_steps") as batch:
        batch.drop_constraint("ck_agent_step_status", type_="check")
        batch.drop_constraint("ck_agent_step_kind", type_="check")
    with op.batch_alter_table("agent_runs") as batch:
        batch.drop_constraint("ck_agent_run_status", type_="check")
