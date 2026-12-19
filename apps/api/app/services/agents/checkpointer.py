"""Durable SQLAlchemy checkpoint saver for LangGraph agent runs.

Checkpoints and pending task writes are persisted in ``agent_checkpoints`` and
``agent_checkpoint_writes`` inside the owning tenant's RLS scope. The saver
serialises with LangGraph's own ``JsonPlusSerializer`` so checkpoints survive
worker restarts and can be resumed by a different process.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Sequence
from typing import Any

from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    get_checkpoint_id,
    get_checkpoint_metadata,
)
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import tenant_scope
from app.services.agents.models import AgentCheckpoint, AgentCheckpointWrite


class DbCheckpointSaver(BaseCheckpointSaver):
    """Postgres/SQLite-backed LangGraph checkpointer scoped to one tenant."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        org_id: uuid.UUID,
    ) -> None:
        super().__init__()
        self.sessionmaker = sessionmaker
        self.org_id = org_id

    def _config_org(self, config: dict[str, Any] | None) -> uuid.UUID:
        configurable = (config or {}).get("configurable") or {}
        raw = configurable.get("org_id")
        if raw:
            try:
                return uuid.UUID(str(raw))
            except ValueError:
                pass
        return self.org_id

    @staticmethod
    def _public_config(
        thread_id: str, checkpoint_ns: str, checkpoint_id: str
    ) -> dict[str, Any]:
        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint_id,
            }
        }

    async def _load_tuple(
        self,
        session: AsyncSession,
        row: AgentCheckpoint,
        requested_config: dict[str, Any],
    ) -> CheckpointTuple:
        writes_result = await session.execute(
            select(AgentCheckpointWrite)
            .where(
                AgentCheckpointWrite.thread_id == row.thread_id,
                AgentCheckpointWrite.checkpoint_ns == row.checkpoint_ns,
                AgentCheckpointWrite.checkpoint_id == row.checkpoint_id,
            )
            .order_by(
                AgentCheckpointWrite.task_path,
                AgentCheckpointWrite.task_id,
                AgentCheckpointWrite.idx,
            )
        )
        writes = writes_result.scalars().all()
        checkpoint: Checkpoint = self.serde.loads_typed(
            (row.checkpoint_type, bytes(row.checkpoint_blob))
        )
        metadata: CheckpointMetadata = self.serde.loads_typed(
            (row.metadata_type, bytes(row.metadata_blob))
        )
        parent_config = (
            self._public_config(row.thread_id, row.checkpoint_ns, row.parent_checkpoint_id)
            if row.parent_checkpoint_id
            else None
        )
        return CheckpointTuple(
            config=self._public_config(row.thread_id, row.checkpoint_ns, row.checkpoint_id),
            checkpoint=checkpoint,
            metadata=metadata,
            parent_config=parent_config,
            pending_writes=[
                (
                    write.task_id,
                    write.channel,
                    self.serde.loads_typed((write.value_type, bytes(write.value_blob))),
                )
                for write in writes
            ],
        )

    async def aget_tuple(self, config: dict[str, Any]) -> CheckpointTuple | None:
        configurable = config["configurable"]
        thread_id = configurable["thread_id"]
        checkpoint_ns = configurable.get("checkpoint_ns", "")
        checkpoint_id = get_checkpoint_id(config)
        org_id = self._config_org(config)
        async with tenant_scope(org_id=org_id):
            async with self.sessionmaker() as session:
                stmt = select(AgentCheckpoint).where(
                    AgentCheckpoint.thread_id == thread_id,
                    AgentCheckpoint.checkpoint_ns == checkpoint_ns,
                )
                if checkpoint_id:
                    stmt = stmt.where(AgentCheckpoint.checkpoint_id == checkpoint_id)
                else:
                    stmt = stmt.order_by(
                        AgentCheckpoint.created_at.desc(),
                        AgentCheckpoint.checkpoint_id.desc(),
                    ).limit(1)
                row = (await session.execute(stmt)).scalars().first()
                if row is None:
                    return None
                return await self._load_tuple(session, row, config)

    async def aput(
        self,
        config: dict[str, Any],
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> dict[str, Any]:
        configurable = config["configurable"]
        thread_id = configurable["thread_id"]
        checkpoint_ns = configurable.get("checkpoint_ns", "")
        parent_checkpoint_id = configurable.get("checkpoint_id")
        checkpoint_id = checkpoint["id"]
        org_id = self._config_org(config)
        checkpoint_type, checkpoint_blob = self.serde.dumps_typed(dict(checkpoint))
        metadata_type, metadata_blob = self.serde.dumps_typed(
            get_checkpoint_metadata(config, metadata)
        )
        async with tenant_scope(org_id=org_id):
            async with self.sessionmaker() as session:
                existing = (
                    await session.execute(
                        select(AgentCheckpoint).where(
                            AgentCheckpoint.thread_id == thread_id,
                            AgentCheckpoint.checkpoint_ns == checkpoint_ns,
                            AgentCheckpoint.checkpoint_id == checkpoint_id,
                        )
                    )
                ).scalar_one_or_none()
                if existing is None:
                    session.add(
                        AgentCheckpoint(
                            org_id=org_id,
                            thread_id=thread_id,
                            checkpoint_ns=checkpoint_ns,
                            checkpoint_id=checkpoint_id,
                            parent_checkpoint_id=parent_checkpoint_id,
                            checkpoint_type=checkpoint_type,
                            checkpoint_blob=checkpoint_blob,
                            metadata_type=metadata_type,
                            metadata_blob=metadata_blob,
                        )
                    )
                else:
                    existing.parent_checkpoint_id = parent_checkpoint_id
                    existing.checkpoint_type = checkpoint_type
                    existing.checkpoint_blob = checkpoint_blob
                    existing.metadata_type = metadata_type
                    existing.metadata_blob = metadata_blob
                await session.commit()
        return self._public_config(thread_id, checkpoint_ns, checkpoint_id)

    async def aput_writes(
        self,
        config: dict[str, Any],
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        configurable = config["configurable"]
        thread_id = configurable["thread_id"]
        checkpoint_ns = configurable.get("checkpoint_ns", "")
        checkpoint_id = configurable["checkpoint_id"]
        org_id = self._config_org(config)
        async with tenant_scope(org_id=org_id):
            async with self.sessionmaker() as session:
                for idx, (channel, value) in enumerate(writes):
                    value_type, value_blob = self.serde.dumps_typed(value)
                    existing = (
                        await session.execute(
                            select(AgentCheckpointWrite.id).where(
                                AgentCheckpointWrite.thread_id == thread_id,
                                AgentCheckpointWrite.checkpoint_ns == checkpoint_ns,
                                AgentCheckpointWrite.checkpoint_id == checkpoint_id,
                                AgentCheckpointWrite.task_id == task_id,
                                AgentCheckpointWrite.idx == idx,
                            )
                        )
                    ).scalar_one_or_none()
                    if existing is not None:
                        continue
                    session.add(
                        AgentCheckpointWrite(
                            org_id=org_id,
                            thread_id=thread_id,
                            checkpoint_ns=checkpoint_ns,
                            checkpoint_id=checkpoint_id,
                            task_id=task_id,
                            idx=idx,
                            channel=channel,
                            value_type=value_type,
                            value_blob=value_blob,
                            task_path=task_path,
                        )
                    )
                await session.commit()

    async def alist(
        self,
        config: dict[str, Any] | None,
        *,
        filter: dict[str, Any] | None = None,
        before: dict[str, Any] | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        configurable = (config or {}).get("configurable") or {}
        thread_filter = configurable.get("thread_id")
        ns_filter = configurable.get("checkpoint_ns")
        checkpoint_filter = get_checkpoint_id(config) if config else None
        before_id = get_checkpoint_id(before) if before else None
        org_id = self._config_org(config)
        async with tenant_scope(org_id=org_id):
            async with self.sessionmaker() as session:
                stmt = select(AgentCheckpoint)
                if thread_filter:
                    stmt = stmt.where(AgentCheckpoint.thread_id == thread_filter)
                if ns_filter is not None:
                    stmt = stmt.where(AgentCheckpoint.checkpoint_ns == ns_filter)
                if checkpoint_filter:
                    stmt = stmt.where(AgentCheckpoint.checkpoint_id == checkpoint_filter)
                stmt = stmt.order_by(
                    AgentCheckpoint.thread_id,
                    AgentCheckpoint.checkpoint_ns,
                    AgentCheckpoint.created_at.desc(),
                    AgentCheckpoint.checkpoint_id.desc(),
                )
                rows = list((await session.execute(stmt)).scalars().all())
                remaining = limit
                for row in rows:
                    if before_id and row.checkpoint_id >= before_id:
                        continue
                    if remaining is not None and remaining <= 0:
                        break
                    item = await self._load_tuple(session, row, config or {})
                    if filter and not all(
                        item.metadata.get(key) == value for key, value in filter.items()
                    ):
                        continue
                    if remaining is not None:
                        remaining -= 1
                    yield item

    async def adelete_thread(self, thread_id: str) -> None:
        async with tenant_scope(org_id=self.org_id):
            async with self.sessionmaker() as session:
                await session.execute(
                    delete(AgentCheckpointWrite).where(
                        AgentCheckpointWrite.thread_id == thread_id
                    )
                )
                await session.execute(
                    delete(AgentCheckpoint).where(AgentCheckpoint.thread_id == thread_id)
                )
                await session.commit()
