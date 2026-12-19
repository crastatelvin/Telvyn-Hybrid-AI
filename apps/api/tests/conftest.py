from __future__ import annotations

import base64
import os

import httpx
import pytest
from asgi_lifespan import LifespanManager

os.environ.setdefault("TELVYN_SECRET_KEY", "test-session-signing-key-that-is-long-enough-123")
os.environ.setdefault(
    "TELVYN_MASTER_KEY", base64.urlsafe_b64encode(b"m" * 32).decode("ascii")
)
os.environ.setdefault("TELVYN_ENV", "test")

from app.config import Settings  # noqa: E402
from app.factory import create_app  # noqa: E402

PG_FULL_URL = os.environ.get("TELVYN_TEST_DATABASE_URL")


async def _prepare_postgres_suite() -> None:
    """Ensure tables exist once and clear rows between tests.

    The full PostgreSQL suite runs as the migration/database owner so RLS is
    exercised separately by ``tests/test_rls.py`` with the limited role.
    """
    from sqlalchemy import text

    from app.db import Base, create_engine

    engine = create_engine(PG_FULL_URL or "")
    async with engine.begin() as connection:
        await connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await connection.run_sync(Base.metadata.create_all)
        tables = [
            row[0]
            for row in (
                await connection.execute(
                    text(
                        "SELECT tablename FROM pg_tables "
                        "WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
                    )
                )
            ).all()
        ]
        if tables:
            quoted = ", ".join(f'"{table}"' for table in tables)
            await connection.execute(text(f"TRUNCATE TABLE {quoted} CASCADE"))
    await engine.dispose()


@pytest.fixture
def settings(tmp_path) -> Settings:
    if PG_FULL_URL:
        database_url = PG_FULL_URL
    else:
        database_url = f"sqlite+aiosqlite:///{tmp_path}/telvyn-test.db"
    return Settings(
        TELVYN_SECRET_KEY="test-session-signing-key-that-is-long-enough-123",
        TELVYN_MASTER_KEY=base64.urlsafe_b64encode(b"m" * 32).decode("ascii"),
        DATABASE_URL=database_url,
        TELVYN_ENV="test",
        TELVYN_COOKIE_SECURE=False,
        TELVYN_AUTO_CREATE_TABLES=True,
        TELVYN_RATE_LIMIT_BACKEND="memory",
        TELVYN_ALLOW_PRIVATE_PROVIDER_URLS=True,
        TELVYN_DEFAULT_PROVIDER="ollama",
        TELVYN_DEFAULT_MODEL="test-model",
        TELVYN_EMBEDDING_PROVIDER="hash",
        TELVYN_STORAGE_BACKEND="local",
        TELVYN_LOCAL_STORAGE_DIR=str(tmp_path / "objects"),
        TELVYN_RAG_INLINE_INGEST=True,
    )


@pytest.fixture
async def application(settings):
    if PG_FULL_URL:
        await _prepare_postgres_suite()
    app = create_app(settings)
    async with LifespanManager(app):
        yield app


@pytest.fixture
async def client(application):
    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
        yield http


def csrf_headers(client: httpx.AsyncClient) -> dict[str, str]:
    token = client.cookies.get("telvyn_csrf")
    assert token
    return {"X-CSRF-Token": token}


async def register(
    client: httpx.AsyncClient,
    *,
    email: str = "owner@example.com",
    password: str = "CorrectHorse9!",
    name: str = "Owner",
) -> dict:
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "name": name},
    )
    assert response.status_code == 201, response.text
    return response.json()
