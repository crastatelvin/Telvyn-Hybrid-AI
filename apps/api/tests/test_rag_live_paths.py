"""Live-path protocol tests: S3 storage, PostgreSQL FTS/pgvector, and BYOK HTTP.

The PostgreSQL and SeaweedFS tests are env-gated so the default SQLite suite
still runs anywhere; the BYOK protocol test starts a real local HTTP server.
"""

from __future__ import annotations

import base64
import json
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.config import Settings
from app.services.rag.embeddings import OpenAICompatEmbedder
from app.services.rag.rerank import CohereReranker, RerankCandidate
from app.services.rag.storage import S3ObjectStorage

PG_FULL_URL = os.environ.get("TELVYN_TEST_DATABASE_URL")
S3_ENDPOINT = os.environ.get("TELVYN_TEST_S3_ENDPOINT")


def _base_settings(tmp_path=None, **overrides) -> Settings:
    values = {
        "TELVYN_SECRET_KEY": "test-session-signing-key-that-is-long-enough-123",
        "TELVYN_MASTER_KEY": base64.urlsafe_b64encode(b"m" * 32).decode("ascii"),
        "TELVYN_ENV": "test",
        "TELVYN_COOKIE_SECURE": False,
        "TELVYN_AUTO_CREATE_TABLES": True,
        "TELVYN_ALLOW_PRIVATE_PROVIDER_URLS": True,
    }
    if tmp_path is not None:
        values["TELVYN_LOCAL_STORAGE_DIR"] = str(tmp_path / "objects")
    values.update(overrides)
    return Settings(**values)


# ---------------------------------------------------------------------------
# S3 storage against SeaweedFS (set TELVYN_TEST_S3_ENDPOINT to run)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not S3_ENDPOINT, reason="set TELVYN_TEST_S3_ENDPOINT to run the S3 test")
async def test_s3_storage_put_get_exists_delete(tmp_path) -> None:
    settings = _base_settings(
        tmp_path,
        TELVYN_STORAGE_BACKEND="s3",
        S3_ENDPOINT=S3_ENDPOINT,
        S3_ACCESS_KEY=os.environ.get("TELVYN_TEST_S3_ACCESS_KEY", "telvyn"),
        S3_SECRET_KEY=os.environ.get("TELVYN_TEST_S3_SECRET_KEY", "telvyn-secret"),
        S3_BUCKET=os.environ.get("TELVYN_TEST_S3_BUCKET", "telvyn-test"),
        S3_REGION=os.environ.get("TELVYN_TEST_S3_REGION", "us-east-1"),
        S3_USE_SSL=os.environ.get("TELVYN_TEST_S3_USE_SSL", "false").lower() == "true",
    )
    storage = S3ObjectStorage(settings)
    key = f"objects/{uuid.uuid4().hex}/sample.md"
    payload = b"# S3 live path\n\nStored in a real S3-compatible backend.\n"

    await storage.put(key, payload, content_type="text/markdown")
    assert await storage.exists(key) is True
    assert await storage.get(key) == payload
    await storage.delete(key)
    assert await storage.exists(key) is False

    from app.errors import AppError

    with pytest.raises(AppError):
        await storage.get("../escape")


# ---------------------------------------------------------------------------
# PostgreSQL FTS + pgvector path (set TELVYN_TEST_DATABASE_URL to run)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not PG_FULL_URL, reason="set TELVYN_TEST_DATABASE_URL to run the PostgreSQL test")
async def test_postgres_vector_and_full_text_paths(client, application) -> None:
    from sqlalchemy import func, select, text

    from app.models import Chunk
    from tests.conftest import csrf_headers, register

    await register(client)
    workspace_id = (await client.get("/api/v1/workspaces")).json()[0]["id"]
    markdown = (
        b"# Incident Response\n\n"
        b"## Rollback\n\n"
        b"The rollback procedure restores the previous database backup and drains the queue.\n\n"
        b"## Unrelated\n\n"
        b"Garden tomatoes need sunlight and regular watering through the summer.\n"
    )
    uploaded = await client.post(
        f"/api/v1/workspaces/{workspace_id}/documents",
        files={"file": ("runbook.md", markdown, "text/markdown")},
        headers=csrf_headers(client),
    )
    assert uploaded.status_code == 201, uploaded.text
    assert uploaded.json()["status"] == "indexed"

    async with application.state.sessionmaker() as session:
        dialect = session.get_bind().dialect.name
        assert dialect == "postgresql"
        chunk_count = (await session.execute(select(func.count()).select_from(Chunk))).scalar_one()
        assert chunk_count >= 2
        # The query compiles and executes against the pgvector/tsvector columns.
        rows = (
            await session.execute(
                select(Chunk.content)
                .where(
                    func.to_tsvector("english", Chunk.content).op("@@")(
                        func.websearch_to_tsquery("english", "rollback database backup")
                    )
                )
                .order_by(func.ts_rank(func.to_tsvector("english", Chunk.content),
                                       func.websearch_to_tsquery("english", "rollback database backup")).desc())
            )
        ).all()
        assert rows and "rollback" in rows[0][0].lower()
        embedding_type = (
            await session.execute(
                text(
                    "SELECT udt_name FROM information_schema.columns "
                    "WHERE table_name = 'chunks' AND column_name = 'embedding'"
                )
            )
        ).scalar_one()
        assert embedding_type == "vector"

    search = await client.post(
        f"/api/v1/workspaces/{workspace_id}/search",
        json={"query": "rollback database backup procedure", "limit": 3},
    )
    assert search.status_code == 200, search.text
    results = search.json()["results"]
    assert results
    assert results[0]["fts_rank"] is not None or results[0]["vector_rank"] is not None


# ---------------------------------------------------------------------------
# BYOK provider protocol over a real local HTTP server
# ---------------------------------------------------------------------------


class _ProtocolHandler(BaseHTTPRequestHandler):
    requests: list[dict] = []

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        length = int(self.headers.get("content-length", "0"))
        body = json.loads(self.rfile.read(length) or b"{}")
        self.__class__.requests.append(
            {
                "path": self.path,
                "authorization": self.headers.get("authorization"),
                "body": body,
            }
        )
        if self.path.endswith("/embeddings"):
            payload = {
                "data": [
                    {"index": 0, "embedding": [1.0, 0.0, 0.0]},
                    {"index": 1, "embedding": [0.0, 1.0, 0.0]},
                ]
            }
        elif self.path.endswith("/rerank"):
            payload = {
                "results": [
                    {"index": 0, "relevance_score": 0.1},
                    {"index": 1, "relevance_score": 0.9},
                ]
            }
        else:
            self.send_response(404)
            self.end_headers()
            return
        encoded = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return


async def test_byok_embedding_and_rerank_http_protocol() -> None:
    _ProtocolHandler.requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ProtocolHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}/v1"
    try:
        embedder = OpenAICompatEmbedder(base_url, "sk-test-embed", "embed-model", 5.0)
        assert await embedder.embed_texts(["alpha", "beta"], "query") == [
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
        ]
        reranker = CohereReranker(base_url, "co-test-rerank", "rerank-model", 5.0)
        scores = await reranker.rerank_scores(
            "rollback question",
            [RerankCandidate(text="first"), RerankCandidate(text="second")],
        )
        assert scores == [0.1, 0.9]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert [row["path"] for row in _ProtocolHandler.requests] == [
        "/v1/embeddings",
        "/v2/rerank",
    ]
    assert _ProtocolHandler.requests[0]["authorization"] == "Bearer sk-test-embed"
    assert _ProtocolHandler.requests[1]["authorization"] == "Bearer co-test-rerank"
    embed_body = _ProtocolHandler.requests[0]["body"]
    assert embed_body["input"] == ["alpha", "beta"]
    rerank_body = _ProtocolHandler.requests[1]["body"]
    assert rerank_body["documents"] == ["first", "second"]
