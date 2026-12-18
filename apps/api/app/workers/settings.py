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
from app.db import create_engine, create_sessionmaker, utcnow
from app.models import UserSession
from app.services.rag.embeddings import get_embedder
from app.services.rag.ingest import process_version
from app.services.rag.storage import get_storage

logger = logging.getLogger(__name__)


async def heartbeat(ctx: dict[str, Any]) -> str:
    return utcnow().isoformat()


async def cleanup_sessions(ctx: dict[str, Any]) -> int:
    sessionmaker = ctx["sessionmaker"]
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


async def ingest_document(ctx: dict[str, Any], version_id: str) -> dict[str, Any]:
    """Arq job: parse, scan, chunk, embed, and index one document version.

    Embedder is None: process_version resolves the document workspace's
    BYOK embedding credential (or the settings default) itself.
    """
    return await process_version(
        ctx["sessionmaker"],
        ctx["storage"],
        None,
        ctx["settings"],
        uuid.UUID(version_id),
    )


async def startup(ctx: dict[str, Any]) -> None:
    settings = Settings()
    engine = create_engine(settings.database_url)
    ctx["engine"] = engine
    ctx["sessionmaker"] = create_sessionmaker(engine)
    ctx["settings"] = settings
    ctx["storage"] = get_storage(settings)
    ctx["embedder"] = get_embedder(settings)
    logger.info("worker started")


async def shutdown(ctx: dict[str, Any]) -> None:
    engine = ctx.get("engine")
    if engine is not None:
        await engine.dispose()
    logger.info("worker stopped")


class WorkerSettings:
    functions = [heartbeat, cleanup_sessions, ingest_document]
    cron_jobs = [cron(cleanup_sessions, minute=17, run_at_startup=True, unique=True)]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(Settings().redis_url)
    max_jobs = 10
    job_timeout = 600
    keep_result = 3600
