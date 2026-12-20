"""Enqueue background agent run jobs on the Arq worker."""

from __future__ import annotations

import uuid
from typing import Any

from app.config import Settings


async def enqueue_agent_run(
    settings: Settings,
    run_id: uuid.UUID,
    *,
    pool: Any | None = None,
) -> Any:
    """Enqueue ``run_agent`` for a run id.

    ``pool`` is the worker context's existing Arq Redis pool when available;
    otherwise a short-lived pool is opened from ``settings.redis_url``.
    """
    from arq import create_pool
    from arq.connections import RedisSettings

    owns_pool = pool is None
    if pool is None:
        pool = await create_pool(RedisSettings.from_dsn(settings.redis_url))
    try:
        return await pool.enqueue_job("run_agent", str(run_id))
    finally:
        if owns_pool:
            await pool.aclose()
