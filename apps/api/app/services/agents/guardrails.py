"""Agent guardrails: spend budgets and concurrency caps by scope.

Per-run budgets (steps, tokens, cost, wall clock) bound a single run. These
limits bound an organization or workspace: how much agent spend is allowed per
day and month, and how many runs may be active at once. All checks run inside
the caller's tenant-scoped session, so RLS still restricts the aggregates to
the acting tenant.

Runs spawned by a parent run's ``delegate_task`` tool are excluded from spend
sums because their cost is already folded into the parent run's counters.
A value of 0 disables the corresponding limit.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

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


async def _enforce_spend(
    session: AsyncSession,
    *,
    scope_label: str,
    scope_filter: Any,
    budgets: tuple[tuple[str, float], ...],
) -> None:
    now = utcnow()
    for period, budget in budgets:
        if budget <= 0:
            continue
        stmt = select(func.coalesce(func.sum(AgentRun.cost_usd), 0.0)).where(
            scope_filter,
            AgentRun.parent_run_id.is_(None),
            AgentRun.created_at >= _period_start(now, period),
        )
        spent = await session.scalar(stmt)
        if float(spent or 0.0) >= budget:
            raise AppError(
                429,
                "agent_budget_exhausted",
                f"The {scope_label} {period} agent budget is exhausted. "
                "Wait for the period to reset or raise the configured limit.",
            )


async def _enforce_concurrency(
    session: AsyncSession,
    *,
    scope_label: str,
    scope_filter: Any,
    limit: int,
    exclude_run_id: uuid.UUID | None,
) -> None:
    if limit <= 0:
        return
    stmt = (
        select(func.count())
        .select_from(AgentRun)
        .where(scope_filter, AgentRun.status.in_(ACTIVE_RUN_STATUSES))
    )
    if exclude_run_id is not None:
        stmt = stmt.where(AgentRun.id != exclude_run_id)
    active = await session.scalar(stmt)
    if int(active or 0) >= limit:
        raise AppError(
            429,
            "agent_concurrency_limit",
            f"Too many agent runs are already active for this {scope_label}. "
            "Wait for one to finish or raise the configured limit.",
        )


async def enforce_org_agent_limits(
    session: AsyncSession,
    settings: Settings,
    org_id: uuid.UUID,
    *,
    exclude_run_id: uuid.UUID | None = None,
    check_concurrency: bool = True,
) -> None:
    """Raise an ``AppError`` when the organization is over its agent limits."""
    await _enforce_spend(
        session,
        scope_label="organization's",
        scope_filter=AgentRun.org_id == org_id,
        budgets=(
            ("daily", settings.agent_daily_budget_usd),
            ("monthly", settings.agent_monthly_budget_usd),
        ),
    )
    if check_concurrency:
        await _enforce_concurrency(
            session,
            scope_label="organization",
            scope_filter=AgentRun.org_id == org_id,
            limit=settings.agent_max_concurrent_runs_per_org,
            exclude_run_id=exclude_run_id,
        )


async def enforce_workspace_agent_limits(
    session: AsyncSession,
    settings: Settings,
    workspace_id: uuid.UUID,
    *,
    exclude_run_id: uuid.UUID | None = None,
    check_concurrency: bool = True,
) -> None:
    """Raise an ``AppError`` when the workspace is over its agent limits."""
    await _enforce_spend(
        session,
        scope_label="workspace's",
        scope_filter=AgentRun.workspace_id == workspace_id,
        budgets=(
            ("daily", settings.agent_workspace_daily_budget_usd),
            ("monthly", settings.agent_workspace_monthly_budget_usd),
        ),
    )
    if check_concurrency:
        await _enforce_concurrency(
            session,
            scope_label="workspace",
            scope_filter=AgentRun.workspace_id == workspace_id,
            limit=settings.agent_max_concurrent_runs_per_workspace,
            exclude_run_id=exclude_run_id,
        )
