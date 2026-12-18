"""Document ingestion, management, and workspace search endpoints."""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload
from starlette.background import BackgroundTask

from app.deps import ContextDep, SessionDep, require_csrf
from app.errors import AppError, NotFoundError
from app.models import Chunk, Document, DocumentVersion
from app.routers.workspaces import get_workspace
from app.schemas import (
    CitationOut,
    DocumentDetailOut,
    DocumentOut,
    DocumentVersionOut,
    SearchRequest,
    SearchResponse,
    UrlIngestRequest,
)
from app.services.audit import record_audit
from app.services.data_lifecycle import build_workspace_export, check_upload_quota
from app.services.rag.embeddings import build_embedder
from app.services.rag.fetch import fetch_url
from app.services.rag.ingest import (
    CreatedDocument,
    create_document,
    create_new_version,
    delete_document,
    enqueue_ingest,
    process_version,
)
from app.services.rag.parsers import is_supported_document
from app.services.rag.rerank import build_reranker
from app.services.rag.retrieval import retrieve
from app.services.security.malware import scan_or_raise

logger = logging.getLogger(__name__)

router = APIRouter(tags=["documents"])


async def get_document(session: SessionDep, org_id: uuid.UUID, document_id: uuid.UUID) -> Document:
    document = (
        await session.execute(
            select(Document)
            .options(selectinload(Document.versions))
            .where(Document.id == document_id, Document.org_id == org_id)
        )
    ).scalar_one_or_none()
    if document is None:
        raise NotFoundError("Document not found.")
    return document


async def _versions(session: SessionDep, document_id: uuid.UUID) -> list[DocumentVersion]:
    return list(
        (
            await session.execute(
                select(DocumentVersion)
                .where(DocumentVersion.document_id == document_id)
                .order_by(DocumentVersion.version)
            )
        )
        .scalars()
        .all()
    )


async def _to_out(
    session: SessionDep,
    document: Document,
    *,
    deduplicated: bool = False,
) -> DocumentOut:
    # Ingestion runs in a separate session, so reload this row and query
    # versions fresh instead of trusting identity-mapped collections.
    await session.refresh(document)
    chunk_count = (
        await session.execute(
            select(func.count()).select_from(Chunk).where(Chunk.document_id == document.id)
        )
    ).scalar_one()
    versions = await _versions(session, document.id)
    latest = versions[-1] if versions else None
    scan_findings: dict[str, int] = {}
    meta = document.meta or {}
    raw_findings = meta.get("scan_findings") if isinstance(meta, dict) else None
    if isinstance(raw_findings, dict):
        scan_findings = {str(key): int(value) for key, value in raw_findings.items() if isinstance(value, int)}
    return DocumentOut(
        id=document.id,
        org_id=document.org_id,
        workspace_id=document.workspace_id,
        title=document.title,
        source_type=document.source_type,
        uri=document.uri,
        sha256=document.sha256,
        status=document.status,
        current_version=document.current_version,
        chunk_count=int(chunk_count),
        version_count=len(versions),
        error=latest.error if latest else None,
        scan_findings=scan_findings,
        deduplicated=deduplicated,
        created_at=document.created_at,
        updated_at=document.updated_at,
    )


async def _process_or_enqueue(request: Request, created: CreatedDocument) -> None:
    settings = request.app.state.settings
    if settings.rag_inline_ingest:
        # embedder=None: process_version resolves the workspace's BYOK
        # embedding credential (or the settings default) itself.
        await process_version(
            request.app.state.sessionmaker,
            request.app.state.storage,
            None,
            settings,
            created.version_id,
        )
    else:
        try:
            await enqueue_ingest(settings, created.version_id)
        except Exception:  # noqa: BLE001 - fall back to inline so uploads never strand
            logger.warning("could not enqueue ingestion; processing inline")
            await process_version(
                request.app.state.sessionmaker,
                request.app.state.storage,
                None,
                settings,
                created.version_id,
            )


@router.get("/workspaces/{workspace_id}/documents", response_model=list[DocumentOut])
async def list_documents(
    workspace_id: uuid.UUID,
    context: ContextDep,
    session: SessionDep,
) -> list[DocumentOut]:
    await get_workspace(session, context.org.id, workspace_id)
    documents = (
        (
            await session.execute(
                select(Document)
                .options(selectinload(Document.versions))
                .where(Document.org_id == context.org.id, Document.workspace_id == workspace_id)
                .order_by(Document.updated_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [await _to_out(session, document) for document in documents]


def _remove_temp_export(path: Path) -> None:
    path.unlink(missing_ok=True)


@router.get("/workspaces/{workspace_id}/export")
async def export_workspace(
    workspace_id: uuid.UUID,
    request: Request,
    context: ContextDep,
    session: SessionDep,
):
    """Export a workspace's documents and conversations as a zip archive."""
    context.require_role("owner", "admin")
    workspace = await get_workspace(session, context.org.id, workspace_id)
    path, _manifest = await build_workspace_export(
        request.app.state.sessionmaker,
        request.app.state.storage,
        org_id=context.org.id,
        workspace_id=workspace_id,
    )
    return FileResponse(
        path,
        filename=f"telvyn-{workspace.slug}.zip",
        background=BackgroundTask(_remove_temp_export, path),
    )


@router.post("/workspaces/{workspace_id}/documents", response_model=DocumentOut, status_code=201)
async def upload_document(
    workspace_id: uuid.UUID,
    request: Request,
    context: ContextDep,
    session: SessionDep,
    file: Annotated[UploadFile, File()],
    title: Annotated[str | None, Form()] = None,
    _csrf: Annotated[None, Depends(require_csrf)] = None,
) -> DocumentOut:
    context.require_role("owner", "admin", "member")
    workspace = await get_workspace(session, context.org.id, workspace_id)
    settings = request.app.state.settings
    limit_bytes = settings.max_upload_mb * 1024 * 1024
    data = await file.read(limit_bytes + 1)
    if len(data) > limit_bytes:
        raise AppError(413, "file_too_large", f"Files are limited to {settings.max_upload_mb} MB.")
    filename = file.filename or "document"
    if not is_supported_document(filename, file.content_type):
        raise AppError(
            415,
            "unsupported_document_type",
            "Unsupported file type. Upload PDF, DOCX, HTML, Markdown, text, or code files.",
        )
    document_title = (title or "").strip() or Path(filename).stem or "Untitled document"
    await check_upload_quota(
        request.app.state.sessionmaker,
        org_id=context.org.id,
        workspace_id=workspace.id,
        settings=settings,
        data=data,
    )
    await scan_or_raise(settings, data, filename)
    created = await create_document(
        request.app.state.sessionmaker,
        request.app.state.storage,
        org_id=context.org.id,
        workspace_id=workspace.id,
        user_id=context.user.id,
        title=document_title[:300],
        source_type="upload",
        uri=None,
        filename=filename,
        content_type=file.content_type,
        data=data,
    )
    if not created.deduplicated:
        await _process_or_enqueue(request, created)
    document = await get_document(session, context.org.id, created.document_id)
    record_audit(
        session,
        action="document.upload",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="document",
        target_id=str(document.id),
        meta={
            "workspace_id": str(workspace.id),
            "sha256_prefix": document.sha256[:12],
            "deduplicated": created.deduplicated,
            "status": document.status,
        },
    )
    await session.commit()
    return await _to_out(session, document, deduplicated=created.deduplicated)


@router.post("/workspaces/{workspace_id}/documents/url", response_model=DocumentOut, status_code=201)
async def ingest_url(
    workspace_id: uuid.UUID,
    payload: UrlIngestRequest,
    request: Request,
    context: ContextDep,
    session: SessionDep,
    _csrf: Annotated[None, Depends(require_csrf)],
) -> DocumentOut:
    context.require_role("owner", "admin", "member")
    workspace = await get_workspace(session, context.org.id, workspace_id)
    settings = request.app.state.settings
    fetched = await fetch_url(payload.url.strip(), settings)
    filename = Path(fetched.final_url.split("?")[0]).name or "page.html"
    if not is_supported_document(filename, fetched.content_type):
        fetched_name = "page.html" if (fetched.content_type or "").startswith("text/html") else filename
    else:
        fetched_name = filename
    document_title = (payload.title or "").strip() or fetched.title or Path(fetched.final_url).path
    await check_upload_quota(
        request.app.state.sessionmaker,
        org_id=context.org.id,
        workspace_id=workspace.id,
        settings=settings,
        data=fetched.data,
    )
    await scan_or_raise(settings, fetched.data, fetched_name)
    created = await create_document(
        request.app.state.sessionmaker,
        request.app.state.storage,
        org_id=context.org.id,
        workspace_id=workspace.id,
        user_id=context.user.id,
        title=document_title[:300],
        source_type="url",
        uri=fetched.final_url,
        filename=fetched_name,
        content_type=fetched.content_type,
        data=fetched.data,
    )
    if not created.deduplicated:
        await _process_or_enqueue(request, created)
    document = await get_document(session, context.org.id, created.document_id)
    record_audit(
        session,
        action="document.upload",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="document",
        target_id=str(document.id),
        meta={"workspace_id": str(workspace.id), "source_type": "url", "deduplicated": created.deduplicated},
    )
    await session.commit()
    return await _to_out(session, document, deduplicated=created.deduplicated)


@router.get("/documents/{document_id}", response_model=DocumentDetailOut)
async def get_document_detail(
    document_id: uuid.UUID,
    context: ContextDep,
    session: SessionDep,
) -> DocumentDetailOut:
    document = await get_document(session, context.org.id, document_id)
    base = await _to_out(session, document)
    versions = await _versions(session, document.id)
    return DocumentDetailOut(
        **base.model_dump(),
        versions=[DocumentVersionOut.model_validate(version) for version in versions],
    )


@router.post("/documents/{document_id}/reindex", response_model=DocumentOut)
async def reindex_document(
    document_id: uuid.UUID,
    request: Request,
    context: ContextDep,
    session: SessionDep,
    _csrf: Annotated[None, Depends(require_csrf)],
) -> DocumentOut:
    context.require_role("owner", "admin", "member")
    document = await get_document(session, context.org.id, document_id)
    created = await create_new_version(
        request.app.state.sessionmaker,
        document.id,
        user_id=context.user.id,
    )
    await _process_or_enqueue(request, created)
    document = await get_document(session, context.org.id, document_id)
    record_audit(
        session,
        action="document.reindex",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="document",
        target_id=str(document.id),
        meta={"version": document.current_version, "status": document.status},
    )
    await session.commit()
    return await _to_out(session, document)


@router.delete("/documents/{document_id}", status_code=204)
async def remove_document(
    document_id: uuid.UUID,
    request: Request,
    context: ContextDep,
    session: SessionDep,
    _csrf: Annotated[None, Depends(require_csrf)],
) -> Response:
    context.require_role("owner", "admin", "member")
    document = await get_document(session, context.org.id, document_id)
    await delete_document(request.app.state.sessionmaker, request.app.state.storage, document.id)
    record_audit(
        session,
        action="document.delete",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="document",
        target_id=str(document.id),
        meta={"title": document.title},
    )
    await session.commit()
    return Response(status_code=204)


@router.post("/workspaces/{workspace_id}/search", response_model=SearchResponse)
async def search_workspace(
    workspace_id: uuid.UUID,
    payload: SearchRequest,
    request: Request,
    context: ContextDep,
    session: SessionDep,
) -> SearchResponse:
    workspace = await get_workspace(session, context.org.id, workspace_id)
    settings = request.app.state.settings
    embedder = await build_embedder(
        session, settings, org_id=context.org.id, workspace_id=workspace.id
    )
    reranker = await build_reranker(
        session, settings, org_id=context.org.id, workspace_id=workspace.id
    )
    citations = await retrieve(
        session,
        settings,
        embedder,
        reranker=reranker,
        org_id=context.org.id,
        workspace_id=workspace.id,
        query=payload.query,
        limit=payload.limit,
    )
    return SearchResponse(
        query=payload.query,
        results=[CitationOut.model_validate(citation.__dict__) for citation in citations],
    )
