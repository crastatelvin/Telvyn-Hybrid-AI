"""Database engine and session management."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import Request
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

if TYPE_CHECKING:
    from sqlalchemy.engine import Connection


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


@dataclass(frozen=True)
class TenantContext:
    """The tenant bounds for the current request or job.

    ``system`` is a trusted bootstrap/maintenance bypass, never set from
    request input. Request-scoped code sets an org (and usually the acting
    user); the database applies both with SET LOCAL on every transaction.
    """

    org_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None
    system: bool = False


tenant_context: ContextVar[TenantContext | None] = ContextVar("telvyn_tenant", default=None)


@asynccontextmanager
async def tenant_scope(
    *,
    org_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    system: bool = False,
) -> AsyncIterator[None]:
    """Run a block (often a worker job or streaming response) as one tenant."""
    token = tenant_context.set(TenantContext(org_id=org_id, user_id=user_id, system=system))
    try:
        yield
    finally:
        tenant_context.reset(token)


async def apply_tenant(
    session: AsyncSession,
    *,
    org_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    system: bool | None = None,
) -> None:
    """Bind the current session/transaction to a tenant.

    SET LOCAL is transaction scoped, so the values disappear on commit/rollback
    and are re-applied by the engine begin hook for later transactions.
    """
    current = tenant_context.get() or TenantContext()
    merged = TenantContext(
        org_id=org_id if org_id is not None else current.org_id,
        user_id=user_id if user_id is not None else current.user_id,
        system=current.system if system is None else system,
    )
    tenant_context.set(merged)
    if not _is_postgres(session):
        return
    if merged.system:
        await session.execute(text("SELECT set_config('telvyn.system', 'on', true)"))
    if merged.org_id is not None:
        await session.execute(
            text("SELECT set_config('telvyn.tenant_id', :value, true)"),
            {"value": str(merged.org_id)},
        )
    if merged.user_id is not None:
        await session.execute(
            text("SELECT set_config('telvyn.user_id', :value, true)"),
            {"value": str(merged.user_id)},
        )


def _is_postgres(session: AsyncSession) -> bool:
    bind = session.bind
    engine = getattr(bind, "sync_engine", bind)
    url = getattr(engine, "url", None)
    return url is not None and url.drivername.startswith("postgresql")


def install_rls(engine: AsyncEngine) -> None:
    """Apply the request/job tenant to every new PostgreSQL transaction.

    SET LOCAL is transaction scoped, so pooled connections cannot leak a
    tenant into a later request. The hook is intentionally silent outside a
    tenant context (health checks, migrations, bootstrap queries).
    """

    @event.listens_for(engine.sync_engine, "begin")
    def _apply_tenant(connection: Connection) -> None:
        ctx = tenant_context.get()
        if ctx is None:
            return
        if ctx.system:
            connection.execute(text("SELECT set_config('telvyn.system', 'on', true)"))
            return
        if ctx.org_id is not None:
            connection.execute(
                text("SELECT set_config('telvyn.tenant_id', :value, true)"),
                {"value": str(ctx.org_id)},
            )
        if ctx.user_id is not None:
            connection.execute(
                text("SELECT set_config('telvyn.user_id', :value, true)"),
                {"value": str(ctx.user_id)},
            )


def asyncpg_url(url: str) -> str:
    """Normalize a generic PostgreSQL DSN to the asyncpg dialect.

    Managed Postgres providers sometimes hand out ``postgresql://`` or
    ``postgres://``; SQLAlchemy would otherwise select a synchronous driver.
    libpq-only options such as ``sslmode``/``channel_binding`` are rewritten to
    asyncpg's ``ssl`` setting (or dropped), since asyncpg rejects them as URL
    query parameters.
    """
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    if not url.startswith("postgresql://"):
        return url

    parts = urlsplit(url)
    sslmode: str | None = None
    params: list[tuple[str, str]] = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if key == "sslmode":
            sslmode = value
        elif key == "channel_binding":
            continue
        else:
            params.append((key, value))

    if sslmode is not None and not any(key == "ssl" for key, _ in params):
        params.append(("ssl", sslmode))

    query = urlencode(params)
    netloc = parts.netloc
    return urlunsplit(("postgresql+asyncpg", netloc, parts.path, query, parts.fragment))


def create_engine(url: str, *, echo: bool = False) -> AsyncEngine:
    url = asyncpg_url(url)
    kwargs: dict[str, object] = {"echo": echo, "pool_pre_ping": True}
    if url.startswith("postgresql"):
        kwargs.update({"pool_size": 10, "max_overflow": 20, "pool_recycle": 1800})
    engine = create_async_engine(url, **kwargs)
    if url.startswith("postgresql"):
        install_rls(engine)
    return engine


_session_factory: async_sessionmaker[AsyncSession] | None = None


def set_session_factory(factory: async_sessionmaker[AsyncSession]) -> None:
    """Register the process-wide sessionmaker used by graph/store helpers."""
    global _session_factory
    _session_factory = factory


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return the active application/worker sessionmaker.

    Graph storage helpers and background jobs use this when they are invoked
    outside a request-scoped FastAPI dependency.
    """
    if _session_factory is None:
        raise RuntimeError("database session factory is not initialized")
    return _session_factory


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    sessionmaker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    async with sessionmaker() as session:
        yield session
