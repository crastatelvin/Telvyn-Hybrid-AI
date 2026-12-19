"""Document ingestion: store, parse, scan, chunk, embed, and index.

The same ``process_version`` routine runs inline from the API (small uploads)
and from the Arq worker job, so behaviour does not depend on who triggered it.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db import utcnow
from app.errors import AppError, NotFoundError
from app.models import Chunk, Document, DocumentVersion
from app.services.rag.chunking import chunk_parsed
from app.services.rag.embeddings import Embedder, build_embedder
from app.services.rag.parsers import parse_document
from app.services.rag.scanning import scan_and_redact
from app.services.rag.storage import ObjectStorage

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CreatedDocument:
    document_id: uuid.UUID
    version_id: uuid.UUID
    deduplicated: bool


def _safe_filename(filename: str) -> str:
    name = Path(filename).name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-._") or "document"
    return cleaned[:120]


def object_key_for(org_id: uuid.UUID, workspace_id: uuid.UUID, sha256: str, filename: str) -> str:
    return f"{org_id}/{workspace_id}/{sha256[:12]}/{_safe_filename(filename)}"


async def create_document(
    sessionmaker: async_sessionmaker[AsyncSession],
    storage: ObjectStorage,
    *,
    org_id: uuid.UUID,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    title: str,
    source_type: str,
    uri: str | None,
    filename: str,
    content_type: str | None,
    data: bytes,
) -> CreatedDocument:
    """Store the object and create the document/version rows (status=processing)."""
    sha256 = hashlib.sha256(data).hexdigest()
    async with sessionmaker() as session:
        existing = (
            await session.execute(
                select(Document).where(
                    Document.workspace_id == workspace_id,
                    Document.org_id == org_id,
                    Document.sha256 == sha256,
                )
            )
        ).scalar_one_or_none()

    if existing is not None:
        async with sessionmaker() as session:
            latest = (
                await session.execute(
                    select(DocumentVersion)
                    .where(DocumentVersion.document_id == existing.id)
                    .order_by(DocumentVersion.version.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if latest is not None and latest.status == "indexed":
                return CreatedDocument(existing.id, latest.id, deduplicated=True)
            if latest is not None and latest.status == "processing":
                return CreatedDocument(existing.id, latest.id, deduplicated=True)

    key = object_key_for(org_id, workspace_id, sha256, filename)
    await storage.put(key, data, content_type)

    async with sessionmaker() as session:
        if existing is None:
            document = Document(
                org_id=org_id,
                workspace_id=workspace_id,
                title=title,
                source_type=source_type,
                uri=uri,
                object_key=key,
                sha256=sha256,
                status="processing",
                current_version=1,
                created_by=user_id,
                meta={"filename": _safe_filename(filename)},
            )
            session.add(document)
            await session.flush()
            version_number = 1
        else:
            # Re-query in this session: `existing` was loaded in the previous
            # session and is detached after that session closed.
            document = await session.get(Document, existing.id)
            if document is None:  # pragma: no cover - deleted concurrently
                raise NotFoundError("Document not found.")
            max_version = (
                await session.execute(
                    select(func.max(DocumentVersion.version)).where(
                        DocumentVersion.document_id == document.id
                    )
                )
            ).scalar_one()
            version_number = int(max_version or 0) + 1
            document.status = "processing"
            document.updated_at = utcnow()
        version = DocumentVersion(
            org_id=org_id,
            workspace_id=workspace_id,
            document_id=document.id,
            version=version_number,
            sha256=sha256,
            object_key=key,
            content_type=content_type,
            size_bytes=len(data),
            status="processing",
            created_by=user_id,
        )
        session.add(version)
        await session.commit()
        await session.refresh(document)
        await session.refresh(version)
        return CreatedDocument(document.id, version.id, deduplicated=False)


async def create_new_version(
    sessionmaker: async_sessionmaker[AsyncSession],
    document_id: uuid.UUID,
    *,
    user_id: uuid.UUID,
) -> CreatedDocument:
    """Create a fresh processing version from the document's stored object (reindex)."""
    async with sessionmaker() as session:
        document = await session.get(Document, document_id)
        if document is None:
            raise NotFoundError("Document not found.")
        latest = (
            await session.execute(
                select(DocumentVersion)
                .where(DocumentVersion.document_id == document.id)
                .order_by(DocumentVersion.version.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if latest is None:
            raise NotFoundError("Document has no stored version to reindex.")
        version = DocumentVersion(
            org_id=document.org_id,
            workspace_id=document.workspace_id,
            document_id=document.id,
            version=int(latest.version) + 1,
            sha256=latest.sha256,
            object_key=latest.object_key,
            content_type=latest.content_type,
            size_bytes=latest.size_bytes,
            status="processing",
            created_by=user_id,
        )
        document.status = "processing"
        session.add(version)
        await session.commit()
        await session.refresh(version)
        return CreatedDocument(document.id, version.id, deduplicated=False)


async def _mark_failed(
    sessionmaker: async_sessionmaker[AsyncSession],
    version_id: uuid.UUID,
    message: str,
) -> None:
    try:
        async with sessionmaker() as session:
            version = await session.get(DocumentVersion, version_id)
            if version is None:
                return
            version.status = "failed"
            version.error = message[:1000]
            document = await session.get(Document, version.document_id)
            if document is not None:
                document.status = "failed"
                document.updated_at = utcnow()
            await session.commit()
    except Exception:  # noqa: BLE001 - failure recording is best-effort
        logger.exception("failed to record ingestion failure for version %s", version_id)


async def process_version(
    sessionmaker: async_sessionmaker[AsyncSession],
    storage: ObjectStorage,
    embedder: Embedder | None,
    settings: Settings,
    version_id: uuid.UUID,
) -> dict[str, object]:
    """Parse, scan, chunk, embed, and index one document version. Returns a summary."""
    try:
        async with sessionmaker() as session:
            version = await session.get(DocumentVersion, version_id)
            if version is None:
                return {"status": "missing", "version_id": str(version_id)}
            document = await session.get(Document, version.document_id)
            if document is None:
                return {"status": "missing", "version_id": str(version_id)}
            object_key = version.object_key
            content_type = version.content_type
            doc_id = document.id
            org_id = document.org_id
            workspace_id = document.workspace_id
            source_uri = document.uri
            fallback_name = Path(object_key).name

        if embedder is None:
            async with sessionmaker() as embed_session:
                embedder = await build_embedder(
                    embed_session, settings, org_id=org_id, workspace_id=workspace_id
                )

        data = await storage.get(object_key)
        parsed = await asyncio.to_thread(parse_document, data, fallback_name, content_type)

        findings: dict[str, int] = {}
        for section in parsed.sections:
            scanned = scan_and_redact(section.text)
            section.text = scanned.text
            for name, count in scanned.findings.items():
                findings[name] = findings.get(name, 0) + count

        drafts = chunk_parsed(
            parsed,
            max_chars=settings.chunk_max_chars,
            overlap_chars=settings.chunk_overlap_chars,
        )
        if not drafts:
            raise AppError(422, "document_empty", "No indexable chunks could be produced from this file.")

        embedding = await embedder.embed_texts([draft.content for draft in drafts], "document")

        async with sessionmaker() as session:
            version = await session.get(DocumentVersion, version_id)
            document = await session.get(Document, doc_id)
            if version is None or document is None:
                return {"status": "missing", "version_id": str(version_id)}
            # Only the newest indexed version keeps chunks; older ones are superseded.
            await session.execute(
                delete(Chunk).where(
                    Chunk.document_id == doc_id,
                    Chunk.document_version_id != version_id,
                )
            )
            await session.execute(
                delete(Chunk).where(Chunk.document_version_id == version_id)
            )
            for index, (draft, vector) in enumerate(zip(drafts, embedding.vectors, strict=True)):
                session.add(
                    Chunk(
                        org_id=org_id,
                        workspace_id=workspace_id,
                        document_id=doc_id,
                        document_version_id=version_id,
                        chunk_index=index,
                        content=draft.content,
                        heading_path=draft.heading_path,
                        page=draft.page,
                        section=draft.section,
                        token_count=draft.token_count,
                        embedding=vector,
                        meta={**draft.meta, "scan_findings": findings},
                    )
                )
            superseded = (
                await session.execute(
                    select(DocumentVersion).where(
                        DocumentVersion.document_id == doc_id,
                        DocumentVersion.id != version_id,
                    )
                )
            ).scalars().all()
            for old in superseded:
                old.status = "superseded"
            version.status = "indexed"
            version.parser = parsed.parser
            version.embedding_model = embedding.model
            version.chunk_count = len(drafts)
            version.error = None
            version.indexed_at = utcnow()
            version.meta = {
                **(version.meta or {}),
                "scan_findings": findings,
                "embedding_provider": embedding.provider,
                "page_count": parsed.page_count,
            }
            document.status = "indexed"
            document.current_version = version.version
            document.sha256 = version.sha256
            document.updated_at = utcnow()
            if parsed.title:
                document.title = parsed.title.strip()[:300]
            document.meta = {
                **(document.meta or {}),
                "scan_findings": findings,
                "parser": parsed.parser,
                "embedding_model": embedding.model,
            }
            await session.commit()
        logger.info(
            "document indexed: %s version=%s chunks=%s",
            doc_id,
            version_id,
            len(drafts),
        )
        return {
            "status": "indexed",
            "document_id": str(doc_id),
            "version_id": str(version_id),
            "chunks": len(drafts),
            "embedding_model": embedding.model,
            "source_uri": source_uri,
        }
    except AppError as exc:
        await _mark_failed(sessionmaker, version_id, exc.message)
        return {"status": "failed", "version_id": str(version_id), "error": exc.message}
    except Exception:  # noqa: BLE001 - worker/API both need a recorded failure, not a crash
        logger.exception("document ingestion failed for version %s", version_id)
        await _mark_failed(
            sessionmaker,
            version_id,
            "Ingestion failed. Check the file format and try again.",
        )
        return {"status": "failed", "version_id": str(version_id)}


async def delete_document(
    sessionmaker: async_sessionmaker[AsyncSession],
    storage: ObjectStorage,
    document_id: uuid.UUID,
) -> None:
    """Delete stored objects and all database rows for a document."""
    async with sessionmaker() as session:
        document = await session.get(Document, document_id)
        if document is None:
            return
        keys = list(
            (
                await session.execute(
                    select(DocumentVersion.object_key).where(
                        DocumentVersion.document_id == document_id
                    )
                )
            ).scalars().all()
        )
        if document.object_key not in keys:
            keys.append(document.object_key)
    for key in dict.fromkeys(keys):
        try:
            await storage.delete(key)
        except Exception:  # noqa: BLE001 - object cleanup is best-effort; DB rows still go
            logger.warning("failed to delete stored object %s", key)
    async with sessionmaker() as session:
        document = await session.get(Document, document_id)
        if document is not None:
            await session.delete(document)
            await session.commit()


async def enqueue_ingest(settings: Settings, version_id: uuid.UUID) -> None:
    """Queue ingestion on the Arq worker. Used when inline ingest is disabled."""
    from arq import create_pool
    from arq.connections import RedisSettings

    pool = await create_pool(RedisSettings.from_dsn(settings.redis_url))
    try:
        await pool.enqueue_job("ingest_document", str(version_id))
    finally:
        await pool.aclose()
