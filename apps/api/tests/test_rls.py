"""PostgreSQL row-level security tests.

These run against a real PostgreSQL instance with a non-superuser, non-owner
application role. Set ``TELVYN_TEST_POSTGRES_URL`` to that URL; SQLite has no
row-level security, so the suite skips when the variable is unset.
"""

from __future__ import annotations

import base64
import os
import uuid

import httpx
import pytest
from asgi_lifespan import LifespanManager
from sqlalchemy import delete, select, update
from sqlalchemy.exc import DBAPIError

from app.config import Settings
from app.db import tenant_scope
from app.factory import create_app
from app.models import Document
from tests.conftest import csrf_headers, register

PG_URL = os.environ.get("TELVYN_TEST_POSTGRES_URL")

pytestmark = pytest.mark.skipif(
    not PG_URL,
    reason="set TELVYN_TEST_POSTGRES_URL to run the PostgreSQL RLS suite",
)

MARKDOWN_A = b"# RLS tenant A\n\nAlpha body that is unique to tenant A.\n"
MARKDOWN_B = b"# RLS tenant B\n\nBeta body that is unique to tenant B.\n"


def _pg_settings(tmp_path) -> Settings:
    assert PG_URL
    return Settings(
        TELVYN_SECRET_KEY="test-session-signing-key-that-is-long-enough-123",
        TELVYN_MASTER_KEY=base64.urlsafe_b64encode(b"m" * 32).decode("ascii"),
        DATABASE_URL=PG_URL,
        TELVYN_ENV="test",
        TELVYN_COOKIE_SECURE=False,
        TELVYN_AUTO_CREATE_TABLES=False,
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
async def pg_stack(tmp_path):
    app = create_app(_pg_settings(tmp_path))
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client_a:
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client_b:
                yield app, client_a, client_b


async def _create_workspace(client: httpx.AsyncClient, name: str) -> str:
    response = await client.post(
        "/api/v1/workspaces",
        json={"name": name},
        headers=csrf_headers(client),
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _upload(client: httpx.AsyncClient, workspace_id: str, content: bytes) -> httpx.Response:
    return await client.post(
        f"/api/v1/workspaces/{workspace_id}/documents",
        files={"file": ("document.md", content, "text/markdown")},
        headers=csrf_headers(client),
    )


async def test_tenant_isolation_is_enforced_by_postgres(pg_stack):
    app, client_a, client_b = pg_stack
    suffix = uuid.uuid4().hex[:8]
    reg_a = await register(client_a, email=f"rls-a-{suffix}@example.com")
    reg_b = await register(client_b, email=f"rls-b-{suffix}@example.com")

    # Login must resolve the membership under the system scope. Without it the
    # runtime role sees no rows under RLS and fails with no_org.
    login = await client_a.post(
        "/api/v1/auth/login",
        json={"email": reg_a["user"]["email"], "password": "CorrectHorse9!"},
    )
    assert login.status_code == 200, login.text
    assert uuid.UUID(login.json()["active_org_id"]) == uuid.UUID(reg_a["active_org_id"])

    org_a, org_b = uuid.UUID(reg_a["active_org_id"]), uuid.UUID(reg_b["active_org_id"])
    user_a, user_b = uuid.UUID(reg_a["user"]["id"]), uuid.UUID(reg_b["user"]["id"])

    ws_a = await _create_workspace(client_a, "A workspace")
    ws_b = await _create_workspace(client_b, "B workspace")
    doc_a = await _upload(client_a, ws_a, MARKDOWN_A)
    doc_b = await _upload(client_b, ws_b, MARKDOWN_B)
    assert doc_a.status_code == 201, doc_a.text
    assert doc_b.status_code == 201, doc_b.text
    doc_a_id, doc_b_id = uuid.UUID(doc_a.json()["id"]), uuid.UUID(doc_b.json()["id"])

    sessionmaker = app.state.sessionmaker

    # Tenant A sees only its own rows.
    async with tenant_scope(org_id=org_a, user_id=user_a), sessionmaker() as session:
        rows = (await session.execute(select(Document).order_by(Document.title))).scalars().all()
        assert {row.id for row in rows} == {doc_a_id}

    # Tenant B sees only its own rows.
    async with tenant_scope(org_id=org_b, user_id=user_b), sessionmaker() as session:
        rows = (await session.execute(select(Document))).scalars().all()
        assert {row.id for row in rows} == {doc_b_id}

    # Without a tenant bound, nothing is visible (fail closed).
    async with sessionmaker() as session:
        assert (await session.execute(select(Document))).scalars().all() == []

    # A cross-tenant insert is rejected by the RLS WITH CHECK clause.
    async with tenant_scope(org_id=org_a, user_id=user_a), sessionmaker() as session:
        session.add(
            Document(
                org_id=org_b,
                workspace_id=ws_b,
                title="intrusion",
                object_key="intrusion",
                sha256="b" * 64,
            )
        )
        with pytest.raises(DBAPIError):
            await session.flush()
        await session.rollback()

    # Cross-tenant updates and deletes affect zero rows.
    async with tenant_scope(org_id=org_a, user_id=user_a), sessionmaker() as session:
        updated = await session.execute(update(Document).where(Document.id == doc_b_id).values(title="hacked"))
        assert updated.rowcount == 0
        deleted = await session.execute(delete(Document).where(Document.id == doc_b_id))
        assert deleted.rowcount == 0
        await session.commit()

    # The application API cannot read across tenants either, while B still
    # retains its own document.
    assert (await client_a.get(f"/api/v1/documents/{doc_b_id}")).status_code in (403, 404)
    response = await client_b.get(f"/api/v1/documents/{doc_b_id}")
    assert response.status_code == 200
    assert response.json()["id"] == str(doc_b_id)


async def test_agent_memory_isolation_is_enforced(pg_stack):
    app, client_a, client_b = pg_stack
    suffix = uuid.uuid4().hex[:8]
    reg_a = await register(client_a, email=f"rls-mem-a-{suffix}@example.com")
    reg_b = await register(client_b, email=f"rls-mem-b-{suffix}@example.com")
    org_a, org_b = uuid.UUID(reg_a["active_org_id"]), uuid.UUID(reg_b["active_org_id"])
    user_a = uuid.UUID(reg_a["user"]["id"])
    ws_a = await _create_workspace(client_a, "A memory workspace")
    ws_b = await _create_workspace(client_b, "B memory workspace")

    created = await client_a.post(
        f"/api/v1/agents/memories?workspace_id={ws_a}",
        json={"content": "tenant-a private deployment note", "scope": "workspace"},
        headers=csrf_headers(client_a),
    )
    assert created.status_code == 201, created.text
    memory_id = uuid.UUID(created.json()["id"])

    listing = await client_b.get(
        f"/api/v1/agents/memories?workspace_id={ws_b}",
        headers=csrf_headers(client_b),
    )
    assert listing.status_code == 200
    assert listing.json() == []

    denied = await client_b.delete(
        f"/api/v1/agents/memories/{memory_id}?workspace_id={ws_b}",
        headers=csrf_headers(client_b),
    )
    assert denied.status_code == 404

    cross = await client_b.get(
        f"/api/v1/agents/memories?workspace_id={ws_a}",
        headers=csrf_headers(client_b),
    )
    assert cross.status_code in (403, 404)

    from app.services.agents.models import AgentMemory

    sessionmaker = app.state.sessionmaker
    async with tenant_scope(org_id=org_a, user_id=user_a), sessionmaker() as session:
        rows = (await session.execute(select(AgentMemory))).scalars().all()
        assert [row.id for row in rows] == [memory_id]

    async with tenant_scope(org_id=org_b), sessionmaker() as session:
        assert (await session.execute(select(AgentMemory))).scalars().all() == []
        session.add(
            AgentMemory(
                org_id=org_a,
                workspace_id=uuid.UUID(ws_b),
                scope="workspace",
                kind="fact",
                content="cross tenant insert",
                source="user",
            )
        )
        with pytest.raises(DBAPIError):
            await session.flush()
        await session.rollback()


async def test_agent_profile_isolation_is_enforced(pg_stack):
    app, client_a, client_b = pg_stack
    suffix = uuid.uuid4().hex[:8]
    reg_a = await register(client_a, email=f"rls-prof-a-{suffix}@example.com")
    reg_b = await register(client_b, email=f"rls-prof-b-{suffix}@example.com")
    org_a, org_b = uuid.UUID(reg_a["active_org_id"]), uuid.UUID(reg_b["active_org_id"])
    user_a = uuid.UUID(reg_a["user"]["id"])

    created = await client_a.post(
        "/api/v1/agents/profiles",
        json={"name": f"tenant-a-profile-{suffix}", "instructions": "tenant a only"},
        headers=csrf_headers(client_a),
    )
    assert created.status_code == 201, created.text
    profile_id = uuid.UUID(created.json()["id"])

    listing = await client_b.get(
        "/api/v1/agents/profiles", headers=csrf_headers(client_b)
    )
    assert listing.status_code == 200
    assert listing.json() == []

    denied = await client_b.get(
        f"/api/v1/agents/profiles/{profile_id}", headers=csrf_headers(client_b)
    )
    assert denied.status_code == 404

    from app.services.agents.models import AgentProfile

    sessionmaker = app.state.sessionmaker
    async with tenant_scope(org_id=org_a, user_id=user_a), sessionmaker() as session:
        rows = (await session.execute(select(AgentProfile))).scalars().all()
        assert [row.id for row in rows] == [profile_id]

    async with tenant_scope(org_id=org_b), sessionmaker() as session:
        assert (await session.execute(select(AgentProfile))).scalars().all() == []
        session.add(AgentProfile(org_id=org_a, name=f"cross-tenant-{suffix}"))
        with pytest.raises(DBAPIError):
            await session.flush()
        await session.rollback()
