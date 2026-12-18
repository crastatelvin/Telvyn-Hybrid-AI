"""Workspace CRUD scoped to the active organization."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import delete, func, select

from app.deps import ContextDep, SessionDep, require_csrf
from app.errors import ConflictError, NotFoundError
from app.models import Workspace
from app.schemas import WorkspaceCreate, WorkspaceOut, WorkspaceUpdate
from app.security import unique_slug
from app.services.audit import record_audit
from app.services.data_lifecycle import remove_workspace_objects

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


async def get_workspace(session: SessionDep, org_id: uuid.UUID, workspace_id: uuid.UUID) -> Workspace:
    workspace = (
        await session.execute(
            select(Workspace).where(Workspace.id == workspace_id, Workspace.org_id == org_id)
        )
    ).scalar_one_or_none()
    if workspace is None:
        raise NotFoundError("Workspace not found.")
    return workspace


@router.get("", response_model=list[WorkspaceOut])
async def list_workspaces(context: ContextDep, session: SessionDep) -> list[Workspace]:
    rows = (
        await session.execute(
            select(Workspace)
            .where(Workspace.org_id == context.org.id)
            .order_by(Workspace.created_at)
        )
    ).scalars()
    return list(rows)


@router.post("", response_model=WorkspaceOut, status_code=201)
async def create_workspace(
    payload: WorkspaceCreate,
    context: ContextDep,
    session: SessionDep,
    _csrf: Annotated[None, Depends(require_csrf)],
) -> Workspace:
    context.require_role("owner", "admin", "member")
    existing = set(
        (
            await session.execute(select(Workspace.slug).where(Workspace.org_id == context.org.id))
        )
        .scalars()
        .all()
    )
    workspace = Workspace(
        org_id=context.org.id,
        name=payload.name,
        slug=unique_slug(payload.name, existing),
        created_by=context.user.id,
    )
    session.add(workspace)
    record_audit(
        session,
        action="workspace.create",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="workspace",
        target_id=str(workspace.id),
    )
    await session.commit()
    await session.refresh(workspace)
    return workspace


@router.patch("/{workspace_id}", response_model=WorkspaceOut)
async def update_workspace(
    workspace_id: uuid.UUID,
    payload: WorkspaceUpdate,
    context: ContextDep,
    session: SessionDep,
    _csrf: Annotated[None, Depends(require_csrf)],
) -> Workspace:
    context.require_role("owner", "admin", "member")
    workspace = await get_workspace(session, context.org.id, workspace_id)
    workspace.name = payload.name
    record_audit(
        session,
        action="workspace.update",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="workspace",
        target_id=str(workspace.id),
    )
    await session.commit()
    await session.refresh(workspace)
    return workspace


@router.delete("/{workspace_id}", status_code=204)
async def delete_workspace(
    workspace_id: uuid.UUID,
    request: Request,
    context: ContextDep,
    session: SessionDep,
    _csrf: Annotated[None, Depends(require_csrf)],
) -> Response:
    context.require_role("owner", "admin")
    await get_workspace(session, context.org.id, workspace_id)
    count = (
        await session.execute(
            select(func.count()).select_from(Workspace).where(Workspace.org_id == context.org.id)
        )
    ).scalar_one()
    if count <= 1:
        raise ConflictError("Keep at least one workspace in the organization.")
    removed_objects = await remove_workspace_objects(
        request.app.state.sessionmaker,
        request.app.state.storage,
        org_id=context.org.id,
        workspace_id=workspace_id,
    )
    await session.execute(
        delete(Workspace).where(Workspace.id == workspace_id, Workspace.org_id == context.org.id)
    )
    record_audit(
        session,
        action="workspace.delete",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="workspace",
        target_id=str(workspace_id),
        meta={"objects_removed": removed_objects},
    )
    await session.commit()
    return Response(status_code=204)
