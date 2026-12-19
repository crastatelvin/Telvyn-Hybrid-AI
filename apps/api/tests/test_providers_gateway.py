"""Gateway expansion tests: Azure, Cohere, new OpenAI-compatible vendors,
no-key local servers, and catalog/options exposure."""

from __future__ import annotations

import httpx

from app.services.providers.azure import AzureOpenAIProvider, normalize_azure_base_url
from app.services.providers.base import ChatDelta, ChatMessage, Usage
from app.services.providers.cohere import CohereProvider, normalize_cohere_base_url
from app.services.providers.openai_compat import OpenAICompatibleProvider
from app.services.providers.registry import SPECS, build_provider
from tests.conftest import csrf_headers, register


def _with_transport(provider, handler):
    provider._client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))  # type: ignore[attr-defined]
    return provider


def test_registry_covers_new_provider_kinds(settings) -> None:
    names = {spec.name for spec in SPECS}
    for expected in {
        "azure", "cohere", "cerebras", "sambanova", "hyperbolic", "novita",
        "siliconflow", "huggingface", "replicate", "lmstudio", "llamacpp",
    }:
        assert expected in names

    azure = build_provider("azure", "key", "https://res.example.com", settings)
    assert isinstance(azure, AzureOpenAIProvider)
    assert azure.api_version == settings.azure_openai_api_version

    cohere = build_provider("cohere", "key", None, settings)
    assert isinstance(cohere, CohereProvider)
    assert cohere.base_url == "https://api.cohere.com/v2"

    lmstudio = build_provider("lmstudio", None, None, settings)
    assert isinstance(lmstudio, OpenAICompatibleProvider)
    assert lmstudio.base_url == settings.lmstudio_base_url

    llamacpp = build_provider("llamacpp", None, None, settings)
    assert llamacpp.base_url == settings.llamacpp_base_url


def test_azure_base_url_normalization() -> None:
    assert normalize_azure_base_url("https://res.example.com/openai/") == "https://res.example.com"
    assert normalize_azure_base_url("https://res.example.com") == "https://res.example.com"
    assert normalize_cohere_base_url("https://api.cohere.com/v1") == "https://api.cohere.com/v2"
    assert normalize_cohere_base_url("https://api.cohere.com") == "https://api.cohere.com/v2"


async def test_azure_stream_uses_deployment_url_and_api_key_header() -> None:
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["api_key"] = request.headers.get("api-key", "")
        body = (
            'data: {"choices":[{"delta":{"content":"Hello "}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"from Azure"}}]}\n\n'
            'data: {"choices":[],"usage":{"prompt_tokens":5,"completion_tokens":3}}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})

    provider = _with_transport(
        AzureOpenAIProvider("secret-key", "https://res.example.com/openai", api_version="2024-10-21"),
        handler,
    )
    deltas = [
        delta
        async for delta in provider.stream_chat(
            [ChatMessage(role="user", content="hi")], "gpt-4o-mini", max_tokens=10, temperature=0.0
        )
    ]
    assert "".join(delta.text for delta in deltas) == "Hello from Azure"
    assert deltas[-1].done
    assert deltas[-1].usage == Usage(input_tokens=5, output_tokens=3)
    assert "/openai/deployments/gpt-4o-mini/chat/completions" in captured["url"]
    assert "api-version=2024-10-21" in captured["url"]
    assert captured["api_key"] == "secret-key"


async def test_cohere_stream_parses_ndjson_events() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        lines = [
            '{"type":"message-start","id":"x"}',
            '{"type":"content-delta","delta":{"message":{"content":{"type":"text","text":"Cohere "}}}}',
            '{"type":"content-delta","delta":{"message":{"content":{"type":"text","text":"streams"}}}}',
            '{"type":"message-end","delta":{"finish_reason":"COMPLETE","usage":{"tokens":{"input":7,"output":2}}}}',
        ]
        return httpx.Response(200, content=("\n".join(lines) + "\n").encode())

    provider = _with_transport(CohereProvider("key", "https://api.cohere.com/v1"), handler)
    assert provider.base_url == "https://api.cohere.com/v2"
    deltas = [
        delta
        async for delta in provider.stream_chat(
            [ChatMessage(role="user", content="hi")], "command-a-03-2025", max_tokens=10, temperature=0.0
        )
    ]
    assert "".join(delta.text for delta in deltas) == "Cohere streams"
    assert deltas[-1].usage == Usage(input_tokens=7, output_tokens=2)


async def test_catalog_and_local_options_include_new_providers(client) -> None:
    await register(client)
    catalog = (await client.get("/api/v1/providers/catalog")).json()
    by_name = {item["name"]: item for item in catalog}
    assert by_name["azure"]["kind"] == "azure"
    assert by_name["cohere"]["kind"] == "cohere"
    assert by_name["cerebras"]["kind"] == "openai"
    assert by_name["lmstudio"]["requires_key"] is False

    options = (await client.get("/api/v1/providers/options")).json()
    providers = {option["provider"]: option for option in options}
    assert providers["lmstudio"]["source"] == "local"
    assert providers["llamacpp"]["source"] == "local"
    assert providers["ollama"]["source"] == "local"


async def test_azure_credential_requires_base_url(client) -> None:
    await register(client)
    response = await client.post(
        "/api/v1/providers",
        json={"provider": "azure", "api_key": "some-key"},
        headers=csrf_headers(client),
    )
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "base_url_required"


class _FakeStream:
    async def stream_chat(self, messages, model, *, max_tokens, temperature):
        yield ChatDelta(text="local answer")
        yield ChatDelta(usage=Usage(input_tokens=3, output_tokens=2), done=True)


async def test_no_key_local_provider_chat_without_credential(client, monkeypatch) -> None:
    seen: dict[str, object] = {}

    def fake_build_provider(name, api_key, base_url, settings):
        seen["name"] = name
        seen["api_key"] = api_key
        return _FakeStream()

    monkeypatch.setattr("app.services.chat.build_provider", fake_build_provider)
    await register(client)
    workspaces = (await client.get("/api/v1/workspaces")).json()
    conversation = await client.post(
        f"/api/v1/workspaces/{workspaces[0]['id']}/conversations",
        json={"title": "Local"},
        headers=csrf_headers(client),
    )
    conversation_id = conversation.json()["id"]

    response = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={"content": "hi", "provider": "lmstudio", "model": "local-model"},
        headers=csrf_headers(client),
    )
    assert response.status_code == 200, response.text
    assert "local answer" in response.text
    assert seen["name"] == "lmstudio"
    assert seen["api_key"] is None
