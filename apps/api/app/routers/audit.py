"""Admin audit log."""

from __future__ import annotations

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from app.deps import AdminDep, SessionDep
from app.models import AuditLog
from app.schemas import AuditEntry, AuditPage

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("", response_model=AuditPage)
async def list_audit(
    context: AdminDep,
    session: SessionDep,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> AuditPage:
    where = AuditLog.org_id == context.org.id
    total = (await session.execute(select(func.count()).select_from(AuditLog).where(where))).scalar_one()
    rows = (
        (
            await session.execute(
                select(AuditLog).where(where).order_by(AuditLog.created_at.desc()).limit(limit).offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return AuditPage(
        items=[AuditEntry.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )
