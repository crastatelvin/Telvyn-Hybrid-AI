"""Conversation CRUD. Chat streaming lives in ``chat``."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.deps import ContextDep, SessionDep, require_csrf
from app.errors import ForbiddenError, NotFoundError
from app.models import Conversation
from app.routers.workspaces import get_workspace
from app.schemas import (
    ConversationCreate,
    ConversationDetail,
    ConversationSummary,
    ConversationUpdate,
    MessageOut,
)
from app.services.audit import record_audit

router = APIRouter(tags=["conversations"])


async def get_conversation(
    session: SessionDep, org_id: uuid.UUID, conversation_id: uuid.UUID
) -> Conversation:
    conversation = (
        await session.execute(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.org_id == org_id,
            )
        )
    ).scalar_one_or_none()
    if conversation is None:
        raise NotFoundError("Conversation not found.")
    return conversation


@router.get("/workspaces/{workspace_id}/conversations", response_model=list[ConversationSummary])
async def list_conversations(
    workspace_id: uuid.UUID, context: ContextDep, session: SessionDep
) -> list[Conversation]:
    await get_workspace(session, context.org.id, workspace_id)
    rows = (
        await session.execute(
            select(Conversation)
            .where(
                Conversation.workspace_id == workspace_id,
                Conversation.org_id == context.org.id,
            )
            .order_by(Conversation.updated_at.desc())
            .limit(200)
        )
    ).scalars()
    return list(rows)


@router.post(
    "/workspaces/{workspace_id}/conversations",
    response_model=ConversationSummary,
    status_code=201,
)
async def create_conversation(
    workspace_id: uuid.UUID,
    payload: ConversationCreate,
    context: ContextDep,
    session: SessionDep,
    _csrf: Annotated[None, Depends(require_csrf)],
) -> Conversation:
    context.require_role("owner", "admin", "member")
    await get_workspace(session, context.org.id, workspace_id)
    conversation = Conversation(
        org_id=context.org.id,
        workspace_id=workspace_id,
        title=(payload.title or "New conversation").strip(),
        created_by=context.user.id,
    )
    session.add(conversation)
    record_audit(
        session,
        action="conversation.create",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="conversation",
        target_id=str(conversation.id),
    )
    await session.commit()
    await session.refresh(conversation)
    return conversation


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
async def get_conversation_detail(
    conversation_id: uuid.UUID, context: ContextDep, session: SessionDep
) -> ConversationDetail:
    conversation = (
        await session.execute(
            select(Conversation)
            .options(selectinload(Conversation.messages))
            .where(
                Conversation.id == conversation_id,
                Conversation.org_id == context.org.id,
            )
        )
    ).scalar_one_or_none()
    if conversation is None:
        raise NotFoundError("Conversation not found.")
    messages = [
        MessageOut.model_validate(message)
        for message in sorted(conversation.messages, key=lambda item: item.created_at)
    ]
    return ConversationDetail(
        id=conversation.id,
        workspace_id=conversation.workspace_id,
        title=conversation.title,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
        messages=messages,
    )


@router.patch("/conversations/{conversation_id}", response_model=ConversationSummary)
async def rename_conversation(
    conversation_id: uuid.UUID,
    payload: ConversationUpdate,
    context: ContextDep,
    session: SessionDep,
    _csrf: Annotated[None, Depends(require_csrf)],
) -> Conversation:
    conversation = await get_conversation(session, context.org.id, conversation_id)
    if conversation.created_by != context.user.id and not context.can_admin:
        raise ForbiddenError("Only the creator or an admin can rename this conversation.")
    conversation.title = payload.title
    await session.commit()
    await session.refresh(conversation)
    return conversation


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(
    conversation_id: uuid.UUID,
    context: ContextDep,
    session: SessionDep,
    _csrf: Annotated[None, Depends(require_csrf)],
) -> Response:
    conversation = await get_conversation(session, context.org.id, conversation_id)
    if conversation.created_by != context.user.id and not context.can_admin:
        raise ForbiddenError("Only the creator or an admin can delete this conversation.")
    await session.delete(conversation)
    record_audit(
        session,
        action="conversation.delete",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="conversation",
        target_id=str(conversation_id),
    )
    await session.commit()
    return Response(status_code=204)
