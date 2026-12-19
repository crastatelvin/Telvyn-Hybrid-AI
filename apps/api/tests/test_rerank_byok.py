"""BYOK rerankers: provider response parsing, credential resolution, and
lexical fallback when a reranker fails."""

from __future__ import annotations

import json
import uuid

import httpx

from app.models import ProviderCredential
from app.services.crypto import SecretBox
from app.services.rag.embeddings import build_embedder
from app.services.rag.rerank import (
    CohereReranker,
    JinaReranker,
    LexicalReranker,
    RerankCandidate,
    VoyageReranker,
    build_reranker,
)
from app.services.rag.retrieval import retrieve
from tests.conftest import csrf_headers, register


def _handler(captured: dict, rows: list[dict]):
    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content.decode())
        return httpx.Response(200, json={"results": rows})

    return handler


async def test_provider_rerankers_align_scores_by_index() -> None:
    rows = [
        {"index": 2, "relevance_score": 0.9},
        {"index": 0, "relevance_score": 0.2},
    ]
    candidates = [RerankCandidate(text="alpha"), RerankCandidate(text="beta"), RerankCandidate(text="gamma")]

    cohere_captured: dict = {}
    cohere = CohereReranker(
        "https://api.cohere.com/v1", "key", "rerank-multilingual-v3.0", 10.0,
        transport=httpx.MockTransport(_handler(cohere_captured, rows)),
    )
    assert cohere.base_url == "https://api.cohere.com/v2"
    assert await cohere.rerank_scores("gamma query", candidates) == [0.2, 0.0, 0.9]

    voyage = VoyageReranker(
        "https://api.voyageai.com/v1", "pa-x", "rerank-2", 10.0,
        transport=httpx.MockTransport(_handler({}, rows)),
    )
    assert await voyage.rerank_scores("gamma query", candidates) == [0.2, 0.0, 0.9]

    jina = JinaReranker(
        "https://api.jina.ai/v1", "jina_x", "jina-reranker-v2-base-multilingual", 10.0,
        transport=httpx.MockTransport(_handler({}, rows)),
    )
    assert await jina.rerank_scores("gamma query", candidates) == [0.2, 0.0, 0.9]


async def test_lexical_reranker_orders_matches_first() -> None:
    reranker = LexicalReranker()
    candidates = [
        RerankCandidate(text="cooking pasta with tomato sauce", title="Recipes"),
        RerankCandidate(text="alembic upgrade head applies migrations", title="Runbook"),
    ]
    scores = await reranker.rerank_scores("alembic migrations", candidates)
    assert scores[1] > scores[0]


async def _org_workspace(client) -> tuple[uuid.UUID, uuid.UUID]:
    me = await register(client)
    workspaces = (await client.get("/api/v1/workspaces")).json()
    return uuid.UUID(me["active_org_id"]), uuid.UUID(workspaces[0]["id"])


async def test_build_reranker_defaults_and_missing_credential(client, application, settings) -> None:
    org_id, workspace_id = await _org_workspace(client)
    async with application.state.sessionmaker() as session:
        lexical = await build_reranker(session, settings, org_id=org_id, workspace_id=workspace_id)
        assert isinstance(lexical, LexicalReranker)

        cohere_settings = settings.model_copy(update={"rerank_provider": "cohere"})
        fallback = await build_reranker(session, cohere_settings, org_id=org_id, workspace_id=workspace_id)
        assert isinstance(fallback, LexicalReranker)


async def test_build_reranker_resolves_cohere_credential(client, application, settings) -> None:
    org_id, workspace_id = await _org_workspace(client)
    async with application.state.sessionmaker() as session:
        session.add(
            ProviderCredential(
                org_id=org_id,
                workspace_id=None,
                provider="cohere",
                label="Rerank",
                ciphertext=SecretBox(settings.master_key_bytes).encrypt(
                    "cohere-key", org_id=str(org_id), provider="cohere"
                ),
                key_hint="****-key",
                base_url=None,
                status="active",
            )
        )
        await session.commit()

    cohere_settings = settings.model_copy(update={"rerank_provider": "cohere"})
    async with application.state.sessionmaker() as session:
        reranker = await build_reranker(session, cohere_settings, org_id=org_id, workspace_id=workspace_id)
    assert isinstance(reranker, CohereReranker)
    assert reranker.model == "rerank-multilingual-v3.0"


class _ExplodingReranker:
    name = "exploding"

    async def rerank_scores(self, query, candidates):
        raise RuntimeError("provider unavailable")


async def test_retrieve_falls_back_when_reranker_fails(client, application, settings) -> None:
    org_id, workspace_id = await _org_workspace(client)
    uploaded = await client.post(
        f"/api/v1/workspaces/{workspace_id}/documents",
        files={
            "file": (
                "runbook.md",
                b"# Runbook\n\nRun `alembic upgrade head` before deploying the API.\n",
                "text/markdown",
            )
        },
        headers=csrf_headers(client),
    )
    assert uploaded.status_code == 201, uploaded.text

    async with application.state.sessionmaker() as session:
        embedder = await build_embedder(session, settings, org_id=org_id, workspace_id=workspace_id)
        citations = await retrieve(
            session,
            settings,
            embedder,
            org_id=org_id,
            workspace_id=workspace_id,
            query="alembic upgrade head",
            limit=3,
            reranker=_ExplodingReranker(),
        )
    assert citations
    assert "alembic" in citations[0].snippet.lower()
