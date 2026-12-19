"""Usage aggregation for the active organization."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.db import utcnow
from app.deps import ContextDep, SessionDep
from app.models import UsageEvent
from app.schemas import UsageDay, UsageSummary

router = APIRouter(prefix="/usage", tags=["usage"])


@router.get("/summary", response_model=UsageSummary)
async def summary(
    context: ContextDep,
    session: SessionDep,
    days: int = Query(default=30, ge=1, le=365),
) -> UsageSummary:
    cutoff = utcnow() - timedelta(days=days)
    rows = (
        (
            await session.execute(
                select(UsageEvent)
                .where(
                    UsageEvent.org_id == context.org.id,
                    UsageEvent.created_at >= cutoff,
                )
                .order_by(UsageEvent.created_at)
                .limit(50000)
            )
        )
        .scalars()
        .all()
    )
    by_day: dict[str, UsageDay] = {}
    by_provider: dict[str, int] = {}
    input_tokens = output_tokens = estimated = 0
    for row in rows:
        day = row.created_at.date().isoformat()
        bucket = by_day.setdefault(day, UsageDay(day=day, requests=0, input_tokens=0, output_tokens=0))
        bucket.requests += 1
        bucket.input_tokens += row.input_tokens or 0
        bucket.output_tokens += row.output_tokens or 0
        input_tokens += row.input_tokens or 0
        output_tokens += row.output_tokens or 0
        estimated += 1 if row.estimated else 0
        by_provider[row.provider] = by_provider.get(row.provider, 0) + 1
    return UsageSummary(
        requests=len(rows),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        estimated_requests=estimated,
        by_day=[by_day[key] for key in sorted(by_day)],
        by_provider=by_provider,
    )
