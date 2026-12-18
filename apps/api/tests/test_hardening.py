"""Hardening tests: malware gate, quotas, export, deletion, and retention."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import socket
import uuid
import zipfile
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from app.db import utcnow
from app.errors import AppError
from app.models import (
    AuditLog,
    Conversation,
    Membership,
    Message,
    User,
    Workspace,
)
from app.services import egress
from app.services.rag.fetch import fetch_url
from app.services.security.malware import scan_or_raise
from app.workers.settings import purge_expired
from tests.conftest import csrf_headers, register

MARKDOWN = b"# Hardening fixture\n\nUnique body for export and quota tests.\n"
DEDUPE_CONTENT = (
    b"# Same content\n\nThis is a repeatable fixture body with enough text "
    b"to produce an indexable chunk.\n"
)


async def _workspace_id(client: httpx.AsyncClient) -> str:
    response = await client.get("/api/v1/workspaces")
    assert response.status_code == 200, response.text
    return response.json()[0]["id"]


async def _create_workspace(client: httpx.AsyncClient, name: str) -> str:
    response = await client.post(
        "/api/v1/workspaces",
        json={"name": name},
        headers=csrf_headers(client),
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _upload(
    client: httpx.AsyncClient,
    workspace_id: str,
    content: bytes,
    filename: str = "document.md",
) -> httpx.Response:
    return await client.post(
        f"/api/v1/workspaces/{workspace_id}/documents",
        files={"file": (filename, content, "text/markdown")},
        headers=csrf_headers(client),
    )


@pytest.fixture
async def quota_client(application):
    application.state.settings = application.state.settings.model_copy(
        update={
            "max_documents_per_workspace": 1,
            "max_workspace_storage_mb": 1024 * 1024,
        }
    )
    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
        yield http


@pytest.fixture
async def storage_client(application):
    application.state.settings = application.state.settings.model_copy(
        update={
            "max_documents_per_workspace": 1000,
            "max_workspace_storage_mb": 1,
        }
    )
    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
        yield http


async def _start_clamd(response_line: bytes) -> tuple[asyncio.AbstractServer, int]:
    async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readexactly(9)  # b"zINSTREAM\0" (no newline)
        while True:
            header = await reader.readexactly(4)
            if header == b"\x00\x00\x00\x00":
                break
            await reader.readexactly(int.from_bytes(header, "big"))
        writer.write(response_line + b"\x00")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = int(server.sockets[0].getsockname()[1])
    return server, port


def _closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def test_clamav_allows_clean_payload(settings):
    server, port = await _start_clamd(b"stream: OK")
    scanned_settings = settings.model_copy(
        update={
            "malware_scanner": "clamav",
            "clamav_host": "127.0.0.1",
            "clamav_port": port,
        }
    )
    try:
        await scan_or_raise(scanned_settings, b"clean file", "clean.txt")
    finally:
        server.close()
        await server.wait_closed()


async def test_clamav_rejects_malware(settings):
    server, port = await _start_clamd(b"stream: Eicar-Test-Signature")
    scanned_settings = settings.model_copy(
        update={
            "malware_scanner": "clamav",
            "clamav_host": "127.0.0.1",
            "clamav_port": port,
        }
    )
    try:
        with pytest.raises(AppError) as excinfo:
            await scan_or_raise(scanned_settings, b"evil payload", "evil.bin")
    finally:
        server.close()
        await server.wait_closed()
    assert excinfo.value.status_code == 422
    assert excinfo.value.code == "malware_detected"


async def test_clamav_fails_closed_when_unavailable(settings):
    scanned_settings = settings.model_copy(
        update={
            "malware_scanner": "clamav",
            "clamav_host": "127.0.0.1",
            "clamav_port": _closed_port(),
        }
    )
    with pytest.raises(AppError) as excinfo:
        await scan_or_raise(scanned_settings, b"anything", "anything.txt")
    assert excinfo.value.status_code == 503
    assert excinfo.value.code == "malware_scanner_unavailable"


async def test_upload_rejected_when_malware_detected(application):
    server, port = await _start_clamd(b"stream: Eicar-Test-Signature")
    application.state.settings = application.state.settings.model_copy(
        update={
            "malware_scanner": "clamav",
            "clamav_host": "127.0.0.1",
            "clamav_port": port,
        }
    )
    transport = httpx.ASGITransport(app=application)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
            await register(http)
            workspace_id = await _workspace_id(http)
            response = await _upload(http, workspace_id, b"evil upload")
            assert response.status_code == 422
            assert response.json()["error"]["code"] == "malware_detected"
    finally:
        server.close()
        await server.wait_closed()


async def test_document_quota_rejects_second_document(quota_client):
    await register(quota_client)
    workspace_id = await _create_workspace(quota_client, "Quota One")
    assert (await _upload(quota_client, workspace_id, b"first document")).status_code == 201

    response = await _upload(quota_client, workspace_id, b"second document")
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "document_quota_exceeded"


async def test_storage_quota_rejects_large_upload(storage_client):
    await register(storage_client)
    workspace_id = await _workspace_id(storage_client)
    response = await _upload(storage_client, workspace_id, b"x" * (2 * 1024 * 1024))
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "storage_quota_exceeded"


async def test_deduplicated_upload_bypasses_quota(quota_client):
    await register(quota_client)
    workspace_id = await _create_workspace(quota_client, "Dedupe")
    first = await _upload(quota_client, workspace_id, DEDUPE_CONTENT)
    assert first.status_code == 201
    assert first.json()["status"] == "indexed", first.json()

    second = await _upload(quota_client, workspace_id, DEDUPE_CONTENT)
    assert second.status_code == 201
    assert second.json()["deduplicated"] is True


async def test_export_contains_documents_and_manifest(client):
    await register(client)
    workspace_id = await _workspace_id(client)
    assert (await _upload(client, workspace_id, MARKDOWN)).status_code == 201

    response = await client.get(f"/api/v1/workspaces/{workspace_id}/export")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/zip")

    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = archive.namelist()
        assert "manifest.json" in names
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["counts"]["documents"] == 1
        assert manifest["counts"]["versions"] >= 1
        assert any(name.startswith("documents/") for name in names)
        assert any(name.endswith(".md") for name in names)


async def test_export_includes_conversation_messages(client, application):
    await register(client)
    workspace_id = await _workspace_id(client)
    async with application.state.sessionmaker() as session:
        workspace = await session.get(Workspace, uuid.UUID(workspace_id))
        user = (await session.execute(select(User).limit(1))).scalar_one()
        conversation = Conversation(
            org_id=workspace.org_id,
            workspace_id=workspace.id,
            title="Export fixture",
            created_by=user.id,
        )
        session.add(conversation)
        await session.flush()
        session.add(
            Message(
                org_id=workspace.org_id,
                conversation_id=conversation.id,
                role="user",
                content="hello export",
            )
        )
        await session.commit()

    response = await client.get(f"/api/v1/workspaces/{workspace_id}/export")
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        conversation_files = [name for name in archive.namelist() if name.startswith("conversations/")]
        assert conversation_files
        exported = json.loads(archive.read(conversation_files[0]))
        assert exported["messages"][0]["content"] == "hello export"


async def test_delete_workspace_removes_documents_and_objects(client, application):
    await register(client)
    workspace_id = await _workspace_id(client)
    assert (await _upload(client, workspace_id, MARKDOWN)).status_code == 201
    await _create_workspace(client, "Second Workspace")

    response = await client.request(
        "DELETE",
        f"/api/v1/workspaces/{workspace_id}",
        headers=csrf_headers(client),
    )
    assert response.status_code == 204, response.text

    documents = await client.get(f"/api/v1/workspaces/{workspace_id}/documents")
    assert documents.status_code == 404

    sha_prefix = hashlib.sha256(MARKDOWN).hexdigest()[:12]
    storage_root = Path(application.state.settings.local_storage_dir)
    leftovers = await asyncio.to_thread(
        lambda: [
            path
            for path in storage_root.rglob("*")
            if path.is_file() and sha_prefix in path.name
        ]
    )
    assert leftovers == []


async def test_retention_purge_deletes_old_audit_logs_but_keeps_recent(client, application):
    await register(client)
    async with application.state.sessionmaker() as session:
        org_id = (
            await session.execute(select(Membership.org_id).limit(1))
        ).scalar_one()
        session.add(
            AuditLog(
                org_id=org_id,
                action="test.old_event",
                created_at=utcnow() - timedelta(days=10),
            )
        )
        session.add(
            AuditLog(org_id=org_id, action="test.recent_event")
        )
        await session.commit()

    settings = application.state.settings.model_copy(update={"audit_retention_days": 1})
    removed = await purge_expired(
        {"sessionmaker": application.state.sessionmaker, "settings": settings}
    )
    assert removed["audit_logs"] >= 1

    async with application.state.sessionmaker() as session:
        old = await session.execute(
            select(func.count()).select_from(AuditLog).where(AuditLog.action == "test.old_event")
        )
        recent = await session.execute(
            select(func.count()).select_from(AuditLog).where(AuditLog.action == "test.recent_event")
        )
        assert old.scalar_one() == 0
        assert recent.scalar_one() == 1


async def _start_http_server(body: bytes) -> tuple[asyncio.AbstractServer, int]:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: "
            + str(len(body)).encode()
            + b"\r\nConnection: close\r\n\r\n"
            + body
        )
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = int(server.sockets[0].getsockname()[1])
    return server, port


async def test_fetch_url_uses_pinned_egress_client(settings):
    server, port = await _start_http_server(b"pinned body")
    try:
        fetched = await fetch_url(f"http://127.0.0.1:{port}/doc.md", settings)
        assert fetched.data == b"pinned body"
    finally:
        server.close()
        await server.wait_closed()


async def test_fetch_url_blocks_private_when_not_allowed(settings):
    server, port = await _start_http_server(b"nope")
    blocked_settings = settings.model_copy(update={"allow_private_provider_urls": False})
    try:
        with pytest.raises(AppError) as excinfo:
            await fetch_url(f"http://127.0.0.1:{port}/doc.md", blocked_settings)
    finally:
        server.close()
        await server.wait_closed()
    assert excinfo.value.status_code == 400
    assert excinfo.value.code == "invalid_url"


async def _start_redirect_server(target: dict[str, str]) -> tuple[asyncio.AbstractServer, int]:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        location = target.get("location", "")
        writer.write(
            b"HTTP/1.1 302 Found\r\nLocation: "
            + location.encode()
            + b"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
        )
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = int(server.sockets[0].getsockname()[1])
    return server, port


async def test_fetch_url_revalidates_every_redirect_host(monkeypatch, settings):
    """A public first hop must not launder a redirect to a private address."""

    target: dict[str, str] = {}
    server, port = await _start_redirect_server(target)
    try:
        addresses = {
            "a.test": ["93.184.216.34"],
            "b.test": ["127.0.0.1"],
        }

        async def fake_resolve_addresses(host, port):
            if host not in addresses:
                raise AppError(403, "egress_unresolvable", "unresolvable")
            return list(addresses[host])

        async def fake_resolve_allowed(host, port_, *, allow_private):
            if host == "a.test":
                # Resolve publicly for validation but connect to the local
                # test server, mimicking the pinned-IP path.
                return "127.0.0.1"
            raise AppError(403, "egress_blocked", "blocked")

        monkeypatch.setattr(egress, "resolve_addresses", fake_resolve_addresses)
        monkeypatch.setattr(egress, "resolve_allowed_ip", fake_resolve_allowed)
        target["location"] = f"http://b.test:{port}/doc.md"
        blocked_settings = settings.model_copy(update={"allow_private_provider_urls": False})

        with pytest.raises(AppError) as excinfo:
            await fetch_url(f"http://a.test:{port}/doc.md", blocked_settings)
        assert excinfo.value.status_code == 400
        assert excinfo.value.code == "invalid_url"
    finally:
        server.close()
        await server.wait_closed()


async def test_resolve_allowed_ip_prefers_public_and_rejects_private_only(monkeypatch):
    class Loop:
        def __init__(self, addresses: list[str]) -> None:
            self._addresses = addresses

        async def getaddrinfo(self, host, port, type=0):
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))
                for address in self._addresses
            ]

    monkeypatch.setattr(
        egress.asyncio, "get_running_loop", lambda: Loop(["93.184.216.34", "127.0.0.1"])
    )
    assert (
        await egress.resolve_allowed_ip("example.com", 443, allow_private=False)
        == "93.184.216.34"
    )

    monkeypatch.setattr(
        egress.asyncio, "get_running_loop", lambda: Loop(["127.0.0.1"])
    )
    with pytest.raises(AppError) as excinfo:
        await egress.resolve_allowed_ip("example.com", 443, allow_private=False)
    assert excinfo.value.code == "egress_blocked"

    assert (
        await egress.resolve_allowed_ip("example.com", 443, allow_private=True)
        == "127.0.0.1"
    )