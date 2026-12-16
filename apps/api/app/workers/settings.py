"""Arq worker: background jobs and scheduled maintenance."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from arq import cron
from arq.connections import RedisSettings
from sqlalchemy import delete

from app.config import Settings
from app.db import create_engine, create_sessionmaker, utcnow
from app.models import UserSession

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


async def startup(ctx: dict[str, Any]) -> None:
    settings = Settings()
    engine = create_engine(settings.database_url)
    ctx["engine"] = engine
    ctx["sessionmaker"] = create_sessionmaker(engine)
    logger.info("worker started")


async def shutdown(ctx: dict[str, Any]) -> None:
    engine = ctx.get("engine")
    if engine is not None:
        await engine.dispose()
    logger.info("worker stopped")


class WorkerSettings:
    functions = [heartbeat, cleanup_sessions]
    cron_jobs = [cron(cleanup_sessions, minute=17, run_at_startup=True, unique=True)]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(Settings().redis_url)
    max_jobs = 10
    job_timeout = 600
    keep_result = 3600
