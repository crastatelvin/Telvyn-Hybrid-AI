"""Tests for Fly runtime-role provisioning guardrails.

The provisioning path itself is exercised against the local PostgreSQL instance
during development; these tests cover the checks that must run before opening a
connection (shared owner role, mismatched targets, non-Postgres URLs).
"""

from __future__ import annotations

import asyncio

from app.cli.provision_runtime_role import provision
from app.db import asyncpg_url


def _set_urls(monkeypatch, runtime: str, owner: str) -> None:
    monkeypatch.setenv("DATABASE_URL", runtime)
    monkeypatch.setenv("MIGRATION_DATABASE_URL", owner)


def test_refuses_shared_owner_role(monkeypatch) -> None:
    _set_urls(
        monkeypatch,
        "postgresql+asyncpg://telvyn:telvyn@localhost:5432/telvyn",
        "postgresql+asyncpg://telvyn:telvyn@localhost:5432/telvyn",
    )
    assert asyncio.run(provision()) == 1


def test_refuses_different_databases(monkeypatch) -> None:
    _set_urls(
        monkeypatch,
        "postgresql+asyncpg://telvyn_app:telvyn@localhost:5432/telvyn_runtime",
        "postgresql+asyncpg://telvyn:telvyn@localhost:5432/telvyn_owner",
    )
    assert asyncio.run(provision()) == 1


def test_refuses_different_hosts(monkeypatch) -> None:
    _set_urls(
        monkeypatch,
        "postgresql+asyncpg://telvyn_app:telvyn@localhost:5432/telvyn",
        "postgresql+asyncpg://telvyn:telvyn@localhost:5433/telvyn",
    )
    assert asyncio.run(provision()) == 1


def test_refuses_non_postgres(monkeypatch) -> None:
    _set_urls(
        monkeypatch,
        "sqlite+aiosqlite:///./test.db",
        "postgresql+asyncpg://telvyn:telvyn@localhost:5432/telvyn",
    )
    assert asyncio.run(provision()) == 1


def test_asyncpg_url_normalizes_generic_dsn() -> None:
    assert asyncpg_url("postgres://u:p@h:5432/db") == "postgresql+asyncpg://u:p@h:5432/db"
    assert asyncpg_url("postgresql://u:p@h:5432/db") == "postgresql+asyncpg://u:p@h:5432/db"
    assert asyncpg_url("postgresql+asyncpg://u:p@h:5432/db") == "postgresql+asyncpg://u:p@h:5432/db"


def test_asyncpg_url_rewrites_libpq_ssl_options() -> None:
    from urllib.parse import parse_qsl, urlsplit

    def query(url: str) -> dict[str, str]:
        parts = urlsplit(url)
        assert parts.scheme == "postgresql+asyncpg"
        return dict(parse_qsl(parts.query))

    rewritten = asyncpg_url("postgresql://u:p@h:5432/db?sslmode=require&channel_binding=require")
    assert rewritten == "postgresql+asyncpg://u:p@h:5432/db?ssl=require"
    assert query(asyncpg_url("postgresql://u:p@h:5432/db?sslmode=verify-full&connect_timeout=5")) == {
        "ssl": "verify-full",
        "connect_timeout": "5",
    }
    assert query(asyncpg_url("postgresql+asyncpg://u:p@h:5432/db?ssl=disable")) == {"ssl": "disable"}
