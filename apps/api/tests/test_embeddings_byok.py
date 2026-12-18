"""BYOK embedding providers: response parsing, dimension fitting, credential
resolution, and router handling for embeddings-only providers."""

from __future__ import annotations

import json
import math
import uuid

import httpx
import pytest

from app.errors import AppError
from app.models import ProviderCredential
from app.services.crypto import SecretBox
from app.services.rag.embeddings import (
    CohereEmbedder,
    Embedder,
    GeminiEmbedder,
    JinaEmbedder,
    OpenAICompatEmbedder,
    VoyageEmbedder,
    build_embedder,
)
from tests.conftest import csrf_headers, register


def _handler(captured: dict, payload: dict):
    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content.decode())
        captured["headers"] = dict(request.headers)
        return httpx.Response(200, json=payload)

    return handler


async def test_openai_compat_embeddings_order_and_dimensions() -> None:
    captured: dict = {}
    payload = {
        "data": [
            {"index": 1, "embedding": [0.0, 1.0]},
            {"index": 0, "embedding": [1.0, 0.0]},
        ]
    }
    impl = OpenAICompatEmbedder(
        "https://api.openai.com/v1",
        "sk-x",
        "text-embedding-3-small",
        10.0,
        dimensions=768,
        transport=httpx.MockTransport(_handler(captured, payload)),
    )
    vectors = await impl.embed_texts(["a", "b"])
    assert vectors == [[1.0, 0.0], [0.0, 1.0]]
    assert captured["body"]["dimensions"] == 768
    assert captured["body"]["input"] == ["a", "b"]


async def test_gemini_batch_embeddings() -> None:
    captured: dict = {}
    payload = {"embeddings": [{"values": [0.1, 0.2]}, {"values": [0.3, 0.4]}]}
    impl = GeminiEmbedder(
        "https://generativelanguage.googleapis.com/v1beta",
        "key",
        "text-embedding-004",
        10.0,
        dimensions=768,
        transport=httpx.MockTransport(_handler(captured, payload)),
    )
    vectors = await impl.embed_texts(["a", "b"], "query")
    assert vectors == [[0.1, 0.2], [0.3, 0.4]]
    assert captured["body"]["requests"][0]["outputDimensionality"] == 768
    assert captured["headers"].get("x-goog-api-key") == "key"


async def test_cohere_embeddings_dict_shape_and_input_type() -> None:
    captured: dict = {}
    payload = {"embeddings": {"float": [[1.0, 0.0]]}}
    impl = CohereEmbedder(
        "https://api.cohere.com/v2",
        "key",
        "embed-multilingual-v3.0",
        10.0,
        dimensions=768,
        transport=httpx.MockTransport(_handler(captured, payload)),
    )
    vectors = await impl.embed_texts(["hello"], "query")
    assert vectors == [[1.0, 0.0]]
    assert captured["body"]["input_type"] == "search_query"
    assert captured["body"]["output_dimension"] == 768


async def test_voyage_and_jina_embeddings() -> None:
    voyage_captured: dict = {}
    voyage = VoyageEmbedder(
        "https://api.voyageai.com/v1",
        "pa-x",
        "voyage-3",
        10.0,
        dimensions=768,
        transport=httpx.MockTransport(_handler(voyage_captured, {"data": [{"index": 0, "embedding": [1.0, 2.0]}]})),
    )
    assert await voyage.embed_texts(["x"], "document") == [[1.0, 2.0]]
    assert voyage_captured["body"]["input_type"] == "document"

    jina_captured: dict = {}
    jina = JinaEmbedder(
        "https://api.jina.ai/v1",
        "jina_x",
        "jina-embeddings-v3",
        10.0,
        dimensions=768,
        transport=httpx.MockTransport(_handler(jina_captured, {"data": [{"index": 0, "embedding": [3.0, 4.0]}]})),
    )
    assert await jina.embed_texts(["x"], "query") == [[3.0, 4.0]]
    assert jina_captured["body"]["task"] == "retrieval.query"
    assert jina_captured["body"]["dimensions"] == 768


class _FakeImpl:
    def __init__(self, dim: int) -> None:
        self.dim = dim

    async def embed_texts(self, texts, input_type="document"):
        return [[3.0, 4.0] + [0.0] * (self.dim - 2) for _ in texts]


async def test_embedder_truncates_longer_vectors(settings) -> None:
    small = settings.model_copy(update={"embedding_dim": 4})
    embedder = Embedder(small, provider_impl=_FakeImpl(6), provider_name="openai", model_name="fake")
    result = await embedder.embed_texts(["hello"])
    assert result.provider == "openai"
    assert result.vectors[0] == pytest.approx([0.6, 0.8, 0.0, 0.0])
    assert math.isclose(math.sqrt(sum(v * v for v in result.vectors[0])), 1.0)


async def test_embedder_rejects_shorter_vectors(settings) -> None:
    small = settings.model_copy(update={"embedding_dim": 4})
    embedder = Embedder(small, provider_impl=_FakeImpl(2), provider_name="openai", model_name="fake")
    with pytest.raises(AppError) as exc:
        await embedder.embed_texts(["hello"])
    assert exc.value.code == "embedding_dimension_mismatch"


async def _org_and_workspace(client, application):
    me = await register(client)
    workspaces = (await client.get("/api/v1/workspaces")).json()
    return uuid.UUID(me["active_org_id"]), uuid.UUID(workspaces[0]["id"])


async def test_build_embedder_falls_back_to_hash_without_credential(client, application, settings) -> None:
    org_id, workspace_id = await _org_and_workspace(client, application)
    configured = settings.model_copy(update={"embedding_provider": "openai", "embedding_fallback": "hash"})
    async with application.state.sessionmaker() as session:
        embedder = await build_embedder(session, configured, org_id=org_id, workspace_id=workspace_id)
    result = await embedder.embed_texts(["hello world"])
    assert result.provider == "hash"
    assert result.model.startswith("hash-lexical-")


async def test_build_embedder_uses_byok_credential(client, application, settings, monkeypatch) -> None:
    org_id, workspace_id = await _org_and_workspace(client, application)
    async with application.state.sessionmaker() as session:
        session.add(
            ProviderCredential(
                org_id=org_id,
                workspace_id=None,
                provider="openai",
                label="Embeddings",
                ciphertext=SecretBox(settings.master_key_bytes).encrypt(
                    "sk-embed-test", org_id=str(org_id), provider="openai"
                ),
                key_hint="****test",
                base_url=None,
                status="active",
            )
        )
        await session.commit()

    async def fake_embed(self, texts, input_type="document"):
        return [[1.0] + [0.0] * 767 for _ in texts]

    monkeypatch.setattr(OpenAICompatEmbedder, "embed_texts", fake_embed)
    configured = settings.model_copy(update={"embedding_provider": "openai", "embedding_fallback": "none"})
    async with application.state.sessionmaker() as session:
        embedder = await build_embedder(session, configured, org_id=org_id, workspace_id=workspace_id)
    result = await embedder.embed_texts(["hello"])
    assert result.provider == "openai"
    assert result.model == "text-embedding-3-small"
    assert len(result.vectors[0]) == 768


async def test_voyage_credential_lifecycle_and_options_exclusion(client, monkeypatch) -> None:
    async def fake_validate(provider_name, api_key, base_url, settings):
        assert provider_name == "voyage"
        return "voyage-3"

    monkeypatch.setattr("app.routers.providers.validate_embedding_credential", fake_validate)
    await register(client)
    created = await client.post(
        "/api/v1/providers",
        json={"provider": "voyage", "api_key": "pa-test-key", "label": "Voyage"},
        headers=csrf_headers(client),
    )
    assert created.status_code == 201, created.text

    options = (await client.get("/api/v1/providers/options")).json()
    assert "voyage" not in {option["provider"] for option in options}

    catalog = (await client.get("/api/v1/providers/catalog")).json()
    voyage = next(item for item in catalog if item["name"] == "voyage")
    assert voyage["kind"] == "embeddings"
