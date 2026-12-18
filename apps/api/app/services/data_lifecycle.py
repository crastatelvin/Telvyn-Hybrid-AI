"""Data lifecycle: upload quotas, workspace export, and object cleanup.

Quota checks run before storage so a rejected upload never writes an object.
Export streams a workspace's documents and conversations into a zip manifest.
Object cleanup runs before the workspace row is deleted so orphaned blobs do
not outlive the database rows.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import tempfile
import zipfile
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import utcnow
from app.errors import AppError, NotFoundError
from app.models import (
    Conversation,
    Document,
    DocumentVersion,
    Message,
    Workspace,
)
from app.services.rag.storage import ObjectStorage

logger = logging.getLogger(__name__)


async def check_upload_quota(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    org_id: UUID,
    workspace_id: UUID,
    settings: Any,
    data: bytes,
) -> None:
    """Reject uploads that would exceed per-workspace document or storage limits.

    Deduplicated uploads return early because they add no new storage.
    """
    sha256 = hashlib.sha256(data).hexdigest()
    async with sessionmaker() as session:
        existing = (
            await session.execute(
                select(Document.id).where(
                    Document.org_id == org_id,
                    Document.workspace_id == workspace_id,
                    Document.sha256 == sha256,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return

        count = (
            await session.execute(
                select(func.count()).select_from(Document).where(
                    Document.org_id == org_id,
                    Document.workspace_id == workspace_id,
                )
            )
        ).scalar_one()
        if count >= settings.max_documents_per_workspace:
            raise AppError(
                429,
                "document_quota_exceeded",
                f"Workspace document limit reached ({settings.max_documents_per_workspace}).",
            )

        stored = (
            await session.execute(
                select(func.coalesce(func.sum(DocumentVersion.size_bytes), 0))
                .select_from(DocumentVersion)
                .join(Document, Document.id == DocumentVersion.document_id)
                .where(Document.org_id == org_id, Document.workspace_id == workspace_id)
            )
        ).scalar_one()
        limit = settings.max_workspace_storage_mb * 1024 * 1024
        if int(stored or 0) + len(data) > limit:
            raise AppError(
                429,
                "storage_quota_exceeded",
                f"Workspace storage limit reached ({settings.max_workspace_storage_mb} MB).",
            )


async def remove_workspace_objects(
    sessionmaker: async_sessionmaker[AsyncSession],
    storage: ObjectStorage,
    *,
    org_id: UUID,
    workspace_id: UUID,
) -> int:
    """Delete every object belonging to a workspace. Returns objects removed."""
    async with sessionmaker() as session:
        document_keys = (
            await session.execute(
                select(Document.object_key).where(
                    Document.org_id == org_id,
                    Document.workspace_id == workspace_id,
                )
            )
        ).scalars().all()
        version_keys = (
            await session.execute(
                select(DocumentVersion.object_key)
                .join(Document, Document.id == DocumentVersion.document_id)
                .where(Document.org_id == org_id, Document.workspace_id == workspace_id)
            )
        ).scalars().all()

    keys = {key for key in [*document_keys, *version_keys] if key}
    removed = 0
    for key in keys:
        try:
            await storage.delete(key)
            removed += 1
        except Exception:  # pragma: no cover - storage-specific failures
            logger.warning("could not delete object %s", key, exc_info=True)
    return removed


async def build_workspace_export(
    sessionmaker: async_sessionmaker[AsyncSession],
    storage: ObjectStorage,
    *,
    org_id: UUID,
    workspace_id: UUID,
) -> tuple[Path, dict[str, Any]]:
    """Build a zip export of a workspace's documents and conversations.

    Returns the temporary zip path and the in-memory manifest. The caller owns
    cleanup of the returned path.
    """
    async with sessionmaker() as session:
        workspace = await session.get(Workspace, workspace_id)
        if workspace is None or workspace.org_id != org_id:
            raise NotFoundError("Workspace not found.")

        documents = (
            await session.execute(
                select(Document)
                .where(Document.org_id == org_id, Document.workspace_id == workspace_id)
                .order_by(Document.created_at)
            )
        ).scalars().all()
        conversations = (
            await session.execute(
                select(Conversation)
                .where(Conversation.org_id == org_id, Conversation.workspace_id == workspace_id)
                .order_by(Conversation.created_at)
            )
        ).scalars().all()

        versions_by_document: dict[UUID, list[DocumentVersion]] = {document.id: [] for document in documents}
        if documents:
            rows = (
                await session.execute(
                    select(DocumentVersion)
                    .where(DocumentVersion.document_id.in_([d.id for d in documents]))
                    .order_by(DocumentVersion.version)
                )
            ).scalars().all()
            for version in rows:
                versions_by_document.setdefault(version.document_id, []).append(version)

        messages_by_conversation: dict[UUID, list[Message]] = {conversation.id: [] for conversation in conversations}
        if conversations:
            rows = (
                await session.execute(
                    select(Message)
                    .where(Message.conversation_id.in_([c.id for c in conversations]))
                    .order_by(Message.created_at)
                )
            ).scalars().all()
            for message in rows:
                messages_by_conversation.setdefault(message.conversation_id, []).append(message)

    handle = tempfile.NamedTemporaryFile(
        prefix="telvyn-export-", suffix=".zip", delete=False
    )
    handle.close()
    path = Path(handle.name)
    counts = {
        "documents": len(documents),
        "versions": 0,
        "conversations": len(conversations),
        "messages": 0,
    }
    warnings: list[str] = []

    try:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            manifest_documents: list[dict[str, Any]] = []
            for document in documents:
                entry: dict[str, Any] = {
                    "id": str(document.id),
                    "title": document.title,
                    "source_type": document.source_type,
                    "uri": document.uri,
                    "sha256": document.sha256,
                    "status": document.status,
                    "current_version": document.current_version,
                    "created_at": document.created_at.isoformat() if document.created_at else None,
                    "versions": [],
                }
                for version in versions_by_document.get(document.id, []):
                    counts["versions"] += 1
                    try:
                        payload = await storage.get(version.object_key)
                    except NotFoundError:
                        warnings.append(
                            f"Missing object for document {document.id} version {version.version}."
                        )
                        continue
                    archive.writestr(
                        f"documents/{document.id}/version-{version.version}/{Path(version.object_key).name}",
                        payload,
                    )
                    entry["versions"].append(
                        {
                            "version": version.version,
                            "sha256": version.sha256,
                            "size_bytes": version.size_bytes,
                            "object_key": version.object_key,
                            "status": version.status,
                        }
                    )
                manifest_documents.append(entry)

            manifest_conversations: list[dict[str, Any]] = []
            for conversation in conversations:
                messages = messages_by_conversation.get(conversation.id, [])
                counts["conversations"] += 1
                counts["messages"] += len(messages)
                manifest_conversations.append(
                    {
                        "id": str(conversation.id),
                        "title": conversation.title,
                        "created_at": conversation.created_at.isoformat() if conversation.created_at else None,
                        "messages": [
                            {
                                "role": message.role,
                                "content": message.content,
                                "created_at": message.created_at.isoformat() if message.created_at else None,
                            }
                            for message in messages
                        ],
                    }
                )
                archive.writestr(
                    f"conversations/{conversation.id}.json",
                    json.dumps(manifest_conversations[-1], indent=2, default=str),
                )

            manifest = {
                "exported_at": utcnow().isoformat(),
                "workspace": {
                    "id": str(workspace.id),
                    "name": workspace.name,
                    "slug": workspace.slug,
                    "org_id": str(org_id),
                },
                "counts": counts,
                "documents": manifest_documents,
                "conversations": manifest_conversations,
                "warnings": warnings,
            }
            archive.writestr("manifest.json", json.dumps(manifest, indent=2, default=str))
    except Exception:
        await asyncio.to_thread(_unlink, path)
        raise

    return path, manifest


def _unlink(path: Path) -> None:
    path.unlink(missing_ok=True)