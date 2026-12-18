"""Streaming chat endpoint."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.db import utcnow
from app.deps import ContextDep, SessionDep, require_csrf
from app.errors import RateLimitError
from app.models import Message
from app.routers.conversations import get_conversation
from app.schemas import ChatRequest
from app.services.chat import (
    make_title,
    prepare_chat,
    stream_chat_events,
)

router = APIRouter(tags=["chat"])


@router.post("/conversations/{conversation_id}/messages")
async def send_message(
    conversation_id: uuid.UUID,
    payload: ChatRequest,
    request: Request,
    context: ContextDep,
    session: SessionDep,
    _csrf: Annotated[None, Depends(require_csrf)],
) -> StreamingResponse:
    context.require_role("owner", "admin", "member")
    conversation = await get_conversation(session, context.org.id, conversation_id)
    settings = request.app.state.settings
    limiter = request.app.state.limiter

    allowed, _ = await limiter.allow(
        f"chat:{context.user.id}",
        limit=settings.chat_rate_limit_per_5m,
        window_seconds=300,
    )
    if not allowed:
        raise RateLimitError("You are sending messages too quickly. Wait a moment and retry.")

    prepared = await prepare_chat(
        session,
        settings,
        org_id=context.org.id,
        workspace_id=conversation.workspace_id,
        conversation_id=conversation.id,
        provider_name=payload.provider,
        model_name=payload.model,
        user_content=payload.content,
        use_knowledge=payload.use_knowledge,
    )

    user_message = Message(
        org_id=context.org.id,
        conversation_id=conversation.id,
        role="user",
        content=payload.content,
    )
    session.add(user_message)
    if conversation.title in {"", "New conversation"}:
        conversation.title = make_title(payload.content)
    conversation.updated_at = utcnow()
    await session.flush()
    user_message_id = user_message.id
    await session.commit()

    request_id = getattr(request.state, "request_id", "-")
    return StreamingResponse(
        stream_chat_events(
            request,
            prepared=prepared,
            conversation=conversation,
            user_message_id=user_message_id,
            user_id=context.user.id,
            request_id=request_id,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
