"""Organization-level agent guardrails: spend budgets and concurrency caps.

Per-run budgets (steps, tokens, cost, wall clock) bound a single run. These
limits bound the whole organization: how much agent spend is allowed per day
and month, and how many runs may be active at once. All checks run inside the
caller's tenant-scoped session, so RLS still restricts the aggregates to the
acting organization.

A value of 0 disables the corresponding limit, keeping self-hosted defaults
unrestricted until an operator configures them.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import utcnow
from app.errors import AppError
from app.services.agents.models import AgentRun

ACTIVE_RUN_STATUSES = ("pending", "running", "waiting_approval", "approved")


def _period_start(now: datetime, period: str) -> datetime:
    if period == "daily":
        return now.replace(hour=0, minute=0, second=0, microsecond=0)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def enforce_org_agent_limits(
    session: AsyncSession,
    settings: Settings,
    org_id: uuid.UUID,
    *,
    exclude_run_id: uuid.UUID | None = None,
    check_concurrency: bool = True,
) -> None:
    """Raise an ``AppError`` when the organization is over its agent limits.

    ``exclude_run_id`` omits the run being executed/resumed from the active
    count so a run never blocks itself.
    """
    now = utcnow()
    budgets = (
        ("daily", settings.agent_daily_budget_usd),
        ("monthly", settings.agent_monthly_budget_usd),
    )
    for period, budget in budgets:
        if budget <= 0:
            continue
        spent = await session.scalar(
            select(func.coalesce(func.sum(AgentRun.cost_usd), 0.0)).where(
                AgentRun.org_id == org_id,
                AgentRun.parent_run_id.is_(None),
                AgentRun.created_at >= _period_start(now, period),
            )
        )
        if float(spent or 0.0) >= budget:
            raise AppError(
                429,
                "agent_budget_exhausted",
                f"The organization's {period} agent budget is exhausted. "
                "Wait for the period to reset or raise the configured limit.",
            )

    limit = settings.agent_max_concurrent_runs_per_org
    if check_concurrency and limit > 0:
        stmt = (
            select(func.count())
            .select_from(AgentRun)
            .where(
                AgentRun.org_id == org_id,
                AgentRun.status.in_(ACTIVE_RUN_STATUSES),
            )
        )
        if exclude_run_id is not None:
            stmt = stmt.where(AgentRun.id != exclude_run_id)
        active = await session.scalar(stmt)
        if int(active or 0) >= limit:
            raise AppError(
                429,
                "agent_concurrency_limit",
                "Too many agent runs are already active for this organization. "
                "Wait for one to finish or raise the configured limit.",
            )
