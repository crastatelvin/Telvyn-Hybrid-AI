"""FastAPI application factory."""

from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_client import Counter, Histogram
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.config import Settings
from app.db import Base, create_engine, create_sessionmaker, set_session_factory
from app.errors import AppError
from app.logging_config import configure_logging, request_id_var
from app.routers import agents, audit, auth, chat, conversations, documents, graph, health, providers, usage, workspaces
from app.services.agents.limits import set_agent_limiter
from app.services.rag.embeddings import get_embedder
from app.services.rag.storage import get_storage
from app.services.ratelimit import RateLimiter

logger = logging.getLogger(__name__)

REQUEST_COUNT = Counter(
    "telvyn_http_requests_total",
    "HTTP requests handled by the API",
    ("method", "route", "status"),
)
REQUEST_LATENCY = Histogram(
    "telvyn_http_request_duration_seconds",
    "HTTP request latency",
    ("method", "route"),
)

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine = create_engine(settings.database_url)
        sessionmaker: async_sessionmaker = create_sessionmaker(engine)
        set_session_factory(sessionmaker)
        app.state.engine = engine
        app.state.sessionmaker = sessionmaker
        app.state.settings = settings
        app.state.limiter = RateLimiter(settings)
        set_agent_limiter(app.state.limiter)
        app.state.storage = get_storage(settings)
        app.state.embedder = get_embedder(settings)

        telemetry_shutdown = None
        if settings.otel_enabled:
            from app.observability import setup_telemetry

            telemetry_shutdown = setup_telemetry(
                settings,
                service_name="telvyn-api",
                engine=engine,
                app=app,
            )

        if settings.auto_create_tables:
            from app import models  # noqa: F401 - registers metadata

            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            logger.info("database tables ensured from metadata")

        logger.info(
            "telvyn api starting",
            extra={"method": "STARTUP", "path": f"env={settings.env}"},
        )
        try:
            yield
        finally:
            if telemetry_shutdown is not None:
                telemetry_shutdown()
            await app.state.limiter.close()
            await engine.dispose()
            logger.info("telvyn api stopped")

    app = FastAPI(
        title="Telvyn API",
        version=health.VERSION,
        description="Multi-tenant chat, BYOK providers, and audit for the Telvyn platform.",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.web_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["Authorization", "Content-Type", "X-CSRF-Token", "X-Org-Id", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )

    @app.middleware("http")
    async def observability(request: Request, call_next: Any):
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        request.state.request_id = request_id
        token = request_id_var.set(request_id)
        started = time.monotonic()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            duration_ms = round((time.monotonic() - started) * 1000, 2)
            route = getattr(request.scope.get("route"), "path", request.url.path)
            if request.url.path not in {"/api/v1/health", "/api/v1/metrics"}:
                REQUEST_COUNT.labels(request.method, route, str(status_code)).inc()
                REQUEST_LATENCY.labels(request.method, route).observe(duration_ms / 1000)
                logger.info(
                    "request",
                    extra={
                        "method": request.method,
                        "path": request.url.path,
                        "status": status_code,
                        "duration_ms": duration_ms,
                    },
                )
            request_id_var.reset(token)

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any):
        response = await call_next(request)
        for header, value in SECURITY_HEADERS.items():
            response.headers.setdefault(header, value)
        response.headers.setdefault("X-Request-ID", getattr(request.state, "request_id", "-"))
        return response

    api = APIRouter(prefix="/api/v1")
    for router in (
        health.router,
        auth.router,
        workspaces.router,
        conversations.router,
        chat.router,
        documents.router,
        providers.router,
        usage.router,
        audit.router,
        agents.router,
        graph.router,
    ):
        api.include_router(router)
    app.include_router(api)

    @app.get("/", include_in_schema=False)
    async def root() -> dict[str, str]:
        return {"name": "Telvyn API", "docs": "/api/docs", "health": "/api/v1/health"}

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        headers = {}
        retry_after = exc.details.get("retry_after")
        if retry_after:
            headers["Retry-After"] = str(retry_after)
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "retryable": exc.retryable,
                    "request_id": getattr(request.state, "request_id", "-"),
                }
            },
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {"field": ".".join(str(part) for part in error.get("loc", [])), "message": error.get("msg", "")}
            for error in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "The request contained invalid fields.",
                    "retryable": False,
                    "request_id": getattr(request.state, "request_id", "-"),
                    "details": details,
                }
            },
        )

    @app.exception_handler(HTTPException)
    async def http_error_handler(request: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": "http_error",
                    "message": str(exc.detail),
                    "retryable": False,
                    "request_id": getattr(request.state, "request_id", "-"),
                }
            },
            headers=exc.headers or {},
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled exception")
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "internal_error",
                    "message": "Something went wrong on the server.",
                    "retryable": True,
                    "request_id": getattr(request.state, "request_id", "-"),
                }
            },
        )

    return app
