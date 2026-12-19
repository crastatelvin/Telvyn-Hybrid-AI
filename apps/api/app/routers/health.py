"""Health, readiness, and metrics endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response
from fastapi.responses import PlainTextResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text

from app.services.providers.registry import SPECS

router = APIRouter(tags=["health"])
VERSION = "0.1.0"


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "version": VERSION}


@router.get("/ready")
async def ready(request: Request, response: Response) -> dict[str, object]:
    components: dict[str, str] = {}
    ok = True
    sessionmaker = request.app.state.sessionmaker
    try:
        async with sessionmaker() as session:
            await session.execute(text("SELECT 1"))
        components["database"] = "ok"
    except Exception:  # noqa: BLE001 - readiness must report, not crash
        components["database"] = "unavailable"
        ok = False

    settings = request.app.state.settings
    if settings.rate_limit_backend == "redis":
        try:
            from redis.asyncio import Redis

            client = Redis.from_url(settings.redis_url)
            await client.ping()
            await client.aclose()
            components["redis"] = "ok"
        except Exception:  # noqa: BLE001
            components["redis"] = "degraded"
    else:
        components["redis"] = "not_configured"

    components["providers"] = f"{len(SPECS)} adapters"
    if not ok:
        response.status_code = 503
    return {
        "status": "ready" if ok else "unavailable",
        "version": VERSION,
        "components": components,
    }


@router.get("/metrics")
async def metrics() -> PlainTextResponse:
    return PlainTextResponse(generate_latest().decode("utf-8"), media_type=CONTENT_TYPE_LATEST)
