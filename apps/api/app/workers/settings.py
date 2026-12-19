"""Arq worker: background jobs and scheduled maintenance."""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from typing import Any

from arq import cron
from arq.connections import RedisSettings
from sqlalchemy import delete

from app.config import Settings
from app.db import create_engine, create_sessionmaker, set_session_factory, tenant_scope, utcnow
from app.models import AuditLog, DocumentVersion, UserSession
from app.services.rag.embeddings import get_embedder
from app.services.rag.ingest import process_version
from app.services.rag.storage import get_storage

logger = logging.getLogger(__name__)


async def heartbeat(ctx: dict[str, Any]) -> str:
    return utcnow().isoformat()


async def cleanup_sessions(ctx: dict[str, Any]) -> int:
    sessionmaker = ctx["sessionmaker"]
    async with tenant_scope(system=True):
        async with sessionmaker() as session:
            cutoff = utcnow() - timedelta(days=30)
            result = await session.execute(
                delete(UserSession).where(
                    (UserSession.expires_at < utcnow())
                    | ((UserSession.revoked_at.is_not(None)) & (UserSession.revoked_at < cutoff))
                )
            )
            await session.commit()
            removed = result.rowcount or 0
    logger.info("session cleanup removed %s rows", removed)
    return removed


async def purge_expired(ctx: dict[str, Any]) -> dict[str, int]:
    """Retention job: delete audit logs past the configured retention window."""
    settings = ctx["settings"]
    sessionmaker = ctx["sessionmaker"]
    removed = {"audit_logs": 0}
    if settings.audit_retention_days > 0:
        cutoff = utcnow() - timedelta(days=settings.audit_retention_days)
        async with tenant_scope(system=True):
            async with sessionmaker() as session:
                result = await session.execute(delete(AuditLog).where(AuditLog.created_at < cutoff))
                await session.commit()
                removed["audit_logs"] = result.rowcount or 0
    logger.info("retention purge removed %s", removed)
    return removed


async def ingest_document(ctx: dict[str, Any], version_id: str) -> dict[str, Any]:
    """Arq job: parse, scan, chunk, embed, and index one document version.

    Embedder is None: process_version resolves the document workspace's
    BYOK embedding credential (or the settings default) itself.
    """
    settings = ctx["settings"]
    sessionmaker = ctx["sessionmaker"]
    storage = ctx["storage"]
    vid = uuid.UUID(version_id)

    # Resolve the owning tenant under the bootstrap scope, then process as that
    # tenant so RLS still scopes every read and write in the job.
    async with tenant_scope(system=True):
        async with sessionmaker() as session:
            version = await session.get(DocumentVersion, vid)
            org_id = version.org_id if version is not None else None
    if org_id is None:
        return {"status": "missing", "version_id": version_id}

    async with tenant_scope(org_id=org_id):
        return await process_version(sessionmaker, storage, None, settings, vid)


async def startup(ctx: dict[str, Any]) -> None:
    settings = Settings()
    engine = create_engine(settings.database_url)
    sessionmaker = create_sessionmaker(engine)
    set_session_factory(sessionmaker)
    ctx["engine"] = engine
    ctx["sessionmaker"] = sessionmaker
    ctx["settings"] = settings
    ctx["storage"] = get_storage(settings)
    ctx["embedder"] = get_embedder(settings)
    from app.observability import setup_telemetry

    ctx["otel_shutdown"] = setup_telemetry(settings, service_name="telvyn-worker", engine=engine)
    logger.info("worker started")


async def shutdown(ctx: dict[str, Any]) -> None:
    otel_shutdown = ctx.get("otel_shutdown")
    if otel_shutdown is not None:
        otel_shutdown()
    engine = ctx.get("engine")
    if engine is not None:
        await engine.dispose()
    logger.info("worker stopped")


class WorkerSettings:
    functions = [heartbeat, cleanup_sessions, ingest_document, purge_expired]
    cron_jobs = [
        cron(cleanup_sessions, minute=17, run_at_startup=True, unique=True),
        cron(purge_expired, hour=3, minute=15, unique=True),
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(Settings().redis_url)
    # arq 0.28 defaults conn_timeout to 1s. Fly -> Upstash latency can exceed
    # that (the /ready probe has measured ~2s), which would kill the worker on
    # a transient slow connect. Allow longer connects and retries instead.
    redis_settings.conn_timeout = 10
    redis_settings.conn_retries = 5
    redis_settings.retry_on_timeout = True
    max_jobs = 10
    job_timeout = 600
    keep_result = 3600
