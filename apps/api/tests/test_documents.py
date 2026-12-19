from __future__ import annotations

import httpx

from tests.conftest import csrf_headers, register

MARKDOWN = b"""# Deployment Runbook

## Migrations

Run `alembic upgrade head` before starting a new API image. The migration
adds the pgvector extension and creates the chunks table with an HNSW index
for cosine similarity searches over document embeddings.

## Backups

Back up Postgres nightly with pg_dump and encrypt the archive with age.
Stored provider credentials cannot be recovered without TELVYN_MASTER_KEY,
so keep that key separately from the database backup.
"""


async def _workspace_id(client: httpx.AsyncClient) -> str:
    response = await client.get("/api/v1/workspaces")
    assert response.status_code == 200, response.text
    return response.json()[0]["id"]


async def _upload(client: httpx.AsyncClient, workspace_id: str, content: bytes = MARKDOWN) -> httpx.Response:
    return await client.post(
        f"/api/v1/workspaces/{workspace_id}/documents",
        files={"file": ("runbook.md", content, "text/markdown")},
        headers=csrf_headers(client),
    )


async def test_upload_indexes_and_search_returns_citations(client: httpx.AsyncClient) -> None:
    await register(client)
    workspace_id = await _workspace_id(client)

    uploaded = await _upload(client, workspace_id)
    assert uploaded.status_code == 201, uploaded.text
    document = uploaded.json()
    assert document["status"] == "indexed"
    assert document["chunk_count"] >= 1
    assert document["deduplicated"] is False

    listed = await client.get(f"/api/v1/workspaces/{workspace_id}/documents")
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [document["id"]]

    search = await client.post(
        f"/api/v1/workspaces/{workspace_id}/search",
        json={"query": "alembic upgrade head migration", "limit": 3},
    )
    assert search.status_code == 200, search.text
    results = search.json()["results"]
    assert results
    assert results[0]["document_id"] == document["id"]
    assert "alembic" in results[0]["snippet"].lower()


async def test_upload_deduplicates_identical_content(client: httpx.AsyncClient) -> None:
    await register(client)
    workspace_id = await _workspace_id(client)
    first = await _upload(client, workspace_id)
    second = await _upload(client, workspace_id)
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["deduplicated"] is True


async def test_reindex_and_delete_propagate(client: httpx.AsyncClient) -> None:
    await register(client)
    workspace_id = await _workspace_id(client)
    uploaded = await _upload(client, workspace_id)
    document_id = uploaded.json()["id"]

    reindexed = await client.post(
        f"/api/v1/documents/{document_id}/reindex",
        headers=csrf_headers(client),
    )
    assert reindexed.status_code == 200, reindexed.text
    assert reindexed.json()["version_count"] == 2
    assert reindexed.json()["status"] == "indexed"

    detail = await client.get(f"/api/v1/documents/{document_id}")
    assert detail.status_code == 200
    assert len(detail.json()["versions"]) == 2

    deleted = await client.request(
        "DELETE", f"/api/v1/documents/{document_id}", headers=csrf_headers(client)
    )
    assert deleted.status_code == 204, deleted.text

    gone = await client.get(f"/api/v1/documents/{document_id}")
    assert gone.status_code == 404

    search = await client.post(
        f"/api/v1/workspaces/{workspace_id}/search",
        json={"query": "alembic upgrade head"},
    )
    assert search.json()["results"] == []


async def test_cross_tenant_document_access_is_denied(client: httpx.AsyncClient) -> None:
    await register(client, email="owner-a@example.com")
    workspace_a = await _workspace_id(client)
    uploaded = await _upload(client, workspace_a)
    document_id = uploaded.json()["id"]

    other = httpx.AsyncClient(
        transport=client._transport,  # type: ignore[attr-defined]
        base_url="http://testserver",
    )
    await register(other, email="owner-b@example.com")
    workspace_b = await _workspace_id(other)

    listed = await other.get(f"/api/v1/workspaces/{workspace_a}/documents")
    assert listed.status_code == 404
    detail = await other.get(f"/api/v1/documents/{document_id}")
    assert detail.status_code == 404
    search = await other.post(
        f"/api/v1/workspaces/{workspace_a}/search", json={"query": "alembic"}
    )
    assert search.status_code == 404
    own = await other.get(f"/api/v1/workspaces/{workspace_b}/documents")
    assert own.json() == []
    await other.aclose()


async def test_unsupported_upload_is_rejected(client: httpx.AsyncClient) -> None:
    await register(client)
    workspace_id = await _workspace_id(client)
    response = await client.post(
        f"/api/v1/workspaces/{workspace_id}/documents",
        files={"file": ("archive.zip", b"PK\x03\x04", "application/zip")},
        headers=csrf_headers(client),
    )
    assert response.status_code == 415
