"""Agent memory storage, recall, and conversation summaries.

All queries filter by organization and workspace first; user-scoped memories
also require the owning user and conversation summaries require the matching
conversation. Expired rows are hidden immediately and purged by the retention
worker.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import utcnow
from app.models import Message
from app.services.agents.models import AgentMemory
from app.services.graph.models import GraphEntity

MEMORY_SCOPES = {"user", "workspace", "conversation"}
MEMORY_KINDS = {"fact", "preference", "summary", "entity"}
_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")


def memory_expiry(settings: Settings, ttl_days: int | None = None) -> datetime | None:
    days = settings.agent_memory_ttl_days if ttl_days is None else ttl_days
    if days <= 0:
        return None
    return utcnow() + timedelta(days=days)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        from datetime import UTC

        return value.replace(tzinfo=UTC)
    return value


async def graph_entity_exists(
    session: AsyncSession, *, org_id: uuid.UUID, entity_id: uuid.UUID
) -> bool:
    value = await session.scalar(
        select(GraphEntity.id).where(
            GraphEntity.id == entity_id,
            GraphEntity.org_id == org_id,
        )
    )
    return value is not None


async def save_memory(
    session: AsyncSession,
    settings: Settings,
    *,
    org_id: uuid.UUID,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID | None,
    content: str,
    scope: str = "workspace",
    kind: str = "fact",
    key: str | None = None,
    source: str = "agent",
    conversation_id: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
    graph_entity_id: uuid.UUID | None = None,
    ttl_days: int | None = None,
) -> tuple[AgentMemory, bool]:
    """Insert a memory or update the matching keyed one. Returns (memory, created)."""
    if scope not in MEMORY_SCOPES:
        raise ValueError("invalid memory scope")
    if kind not in MEMORY_KINDS:
        raise ValueError("invalid memory kind")
    if scope == "user" and user_id is None:
        raise ValueError("user scope requires a user")
    if scope == "conversation" and conversation_id is None:
        raise ValueError("conversation scope requires a conversation_id")
    if not content.strip():
        raise ValueError("memory content cannot be empty")

    expires_at = memory_expiry(settings, ttl_days)
    existing: AgentMemory | None = None
    if key:
        stmt = select(AgentMemory).where(
            AgentMemory.org_id == org_id,
            AgentMemory.workspace_id == workspace_id,
            AgentMemory.scope == scope,
            AgentMemory.key == key,
        )
        if scope == "user":
            stmt = stmt.where(AgentMemory.user_id == user_id)
        elif scope == "conversation":
            stmt = stmt.where(AgentMemory.conversation_id == conversation_id)
        stmt = stmt.order_by(AgentMemory.updated_at.desc()).limit(1)
        existing = (await session.execute(stmt)).scalars().first()

    now = utcnow()
    if existing is not None:
        existing.content = content
        existing.kind = kind
        existing.source = source
        existing.run_id = run_id
        existing.graph_entity_id = graph_entity_id
        existing.expires_at = expires_at
        existing.updated_at = now
        await session.flush()
        return existing, False

    memory = AgentMemory(
        org_id=org_id,
        workspace_id=workspace_id,
        user_id=user_id,
        conversation_id=conversation_id,
        run_id=run_id,
        graph_entity_id=graph_entity_id,
        scope=scope,
        kind=kind,
        key=key,
        content=content.strip(),
        source=source,
        created_at=now,
        updated_at=now,
        expires_at=expires_at,
    )
    session.add(memory)
    await session.flush()
    return memory, True


async def recall_memories(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID | None,
    conversation_id: uuid.UUID | None = None,
    query: str | None = None,
    scope: str = "all",
    kind: str | None = None,
    graph_entity_id: uuid.UUID | None = None,
    limit: int = 8,
) -> list[AgentMemory]:
    """Fetch non-expired memories in the workspace, ranked by query overlap."""
    now = utcnow()
    conditions = [
        AgentMemory.org_id == org_id,
        AgentMemory.workspace_id == workspace_id,
        or_(AgentMemory.expires_at.is_(None), AgentMemory.expires_at > now),
    ]

    if scope == "user":
        if user_id is None:
            return []
        conditions.append(AgentMemory.scope == "user")
        conditions.append(AgentMemory.user_id == user_id)
    elif scope == "workspace":
        conditions.append(AgentMemory.scope == "workspace")
    elif scope == "conversation":
        if conversation_id is None:
            return []
        conditions.append(AgentMemory.scope == "conversation")
        conditions.append(AgentMemory.conversation_id == conversation_id)
    elif scope == "all":
        visible = [AgentMemory.scope == "workspace"]
        if user_id is not None:
            visible.append(and_(AgentMemory.scope == "user", AgentMemory.user_id == user_id))
        if conversation_id is not None:
            visible.append(
                and_(
                    AgentMemory.scope == "conversation",
                    AgentMemory.conversation_id == conversation_id,
                )
            )
        conditions.append(or_(*visible))
    else:
        return []

    if kind:
        conditions.append(AgentMemory.kind == kind)
    if graph_entity_id is not None:
        conditions.append(AgentMemory.graph_entity_id == graph_entity_id)

    rows = list(
        (
            await session.execute(
                select(AgentMemory)
                .where(*conditions)
                .order_by(AgentMemory.updated_at.desc())
                .limit(200)
            )
        )
        .scalars()
        .all()
    )

    if query and query.strip():
        query_tokens = set(_TOKEN_RE.findall(query.lower()))
        if query_tokens:
            def score(memory: AgentMemory) -> int:
                haystack = f"{memory.key or ''} {memory.content}".lower()
                return len(query_tokens & set(_TOKEN_RE.findall(haystack)))

            scored = [(score(m), m) for m in rows]
            scored.sort(
                key=lambda item: (
                    item[0],
                    _aware(item[1].updated_at) or now,
                ),
                reverse=True,
            )
            rows = [m for _, m in scored]

    return rows[: max(1, limit)]


async def list_memories(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    scope: str = "all",
    kind: str | None = None,
    conversation_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[AgentMemory]:
    """List visible, non-expired memories for the memory management API.

    Workspace and conversation memories are visible to every member of the
    workspace; user-scoped memories are only visible to their owning user.
    """
    now = utcnow()
    conditions = [
        AgentMemory.org_id == org_id,
        AgentMemory.workspace_id == workspace_id,
        or_(AgentMemory.expires_at.is_(None), AgentMemory.expires_at > now),
    ]
    if scope == "user":
        conditions.append(AgentMemory.scope == "user")
        conditions.append(AgentMemory.user_id == user_id)
    elif scope == "workspace":
        conditions.append(AgentMemory.scope == "workspace")
    elif scope == "conversation":
        conditions.append(AgentMemory.scope == "conversation")
    elif scope == "all":
        conditions.append(
            or_(
                AgentMemory.scope == "workspace",
                and_(AgentMemory.scope == "user", AgentMemory.user_id == user_id),
                AgentMemory.scope == "conversation",
            )
        )
    else:
        return []
    if kind:
        conditions.append(AgentMemory.kind == kind)
    if conversation_id is not None:
        conditions.append(AgentMemory.conversation_id == conversation_id)
    stmt = (
        select(AgentMemory)
        .where(*conditions)
        .order_by(AgentMemory.updated_at.desc())
        .limit(max(1, min(limit, 200)))
        .offset(max(0, offset))
    )
    return list((await session.execute(stmt)).scalars().all())


def serialize_memory(memory: AgentMemory, *, max_content: int = 4000) -> dict[str, Any]:
    return {
        "id": str(memory.id),
        "scope": memory.scope,
        "kind": memory.kind,
        "key": memory.key,
        "content": memory.content[:max_content],
        "graph_entity_id": str(memory.graph_entity_id) if memory.graph_entity_id else None,
        "conversation_id": str(memory.conversation_id) if memory.conversation_id else None,
        "source": memory.source,
        "updated_at": _aware(memory.updated_at).isoformat() if memory.updated_at else None,
        "expires_at": _aware(memory.expires_at).isoformat() if memory.expires_at else None,
    }


async def maybe_summarize_conversation(
    session: AsyncSession,
    settings: Settings,
    *,
    org_id: uuid.UUID,
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID | None,
) -> AgentMemory | None:
    """Upsert a conversation summary memory every N messages.

    The summary is extractive and deterministic (no extra provider call): it
    keeps the latest N turns, truncated per turn and overall.
    """
    every = settings.agent_conversation_summary_every
    count = await session.scalar(
        select(func.count())
        .select_from(Message)
        .where(
            Message.org_id == org_id,
            Message.conversation_id == conversation_id,
        )
    )
    total = int(count or 0)
    if total < every or total % every != 0:
        return None

    rows = list(
        (
            await session.execute(
                select(Message)
                .where(
                    Message.org_id == org_id,
                    Message.conversation_id == conversation_id,
                )
                .order_by(Message.created_at.desc())
                .limit(every)
            )
        )
        .scalars()
        .all()
    )
    lines: list[str] = []
    for row in reversed(rows):
        if row.role not in {"user", "assistant"}:
            continue
        label = "User" if row.role == "user" else "Assistant"
        text = " ".join(row.content.split())
        if len(text) > 400:
            text = text[:400] + "…"
        lines.append(f"{label}: {text}")
    summary = "Conversation summary (latest messages):\n" + "\n".join(lines)
    if len(summary) > 6000:
        summary = summary[:6000]

    existing = (
        await session.execute(
            select(AgentMemory)
            .where(
                AgentMemory.org_id == org_id,
                AgentMemory.workspace_id == workspace_id,
                AgentMemory.scope == "conversation",
                AgentMemory.kind == "summary",
                AgentMemory.conversation_id == conversation_id,
            )
            .order_by(AgentMemory.updated_at.desc())
            .limit(1)
        )
    ).scalars().first()

    expires_at = memory_expiry(settings)
    now = utcnow()
    if existing is not None:
        existing.content = summary
        existing.updated_at = now
        existing.expires_at = expires_at
        await session.flush()
        return existing

    memory = AgentMemory(
        org_id=org_id,
        workspace_id=workspace_id,
        user_id=user_id,
        conversation_id=conversation_id,
        scope="conversation",
        kind="summary",
        key=None,
        content=summary,
        source="summary",
        created_at=now,
        updated_at=now,
        expires_at=expires_at,
    )
    session.add(memory)
    await session.flush()
    return memory
