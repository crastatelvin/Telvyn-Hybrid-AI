"""Database engine and session management."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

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
    """
    if url.startswith("postgres://"):
        return "postgresql+asyncpg://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return "postgresql+asyncpg://" + url[len("postgresql://"):]
    return url


def create_engine(url: str, *, echo: bool = False) -> AsyncEngine:
    url = asyncpg_url(url)
    kwargs: dict[str, object] = {"echo": echo, "pool_pre_ping": True}
    if url.startswith("postgresql"):
        kwargs.update({"pool_size": 10, "max_overflow": 20, "pool_recycle": 1800})
    engine = create_async_engine(url, **kwargs)
    if url.startswith("postgresql"):
        install_rls(engine)
    return engine


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    sessionmaker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    async with sessionmaker() as session:
        yield session
