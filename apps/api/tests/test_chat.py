from __future__ import annotations

from collections.abc import AsyncIterator

from app.errors import ProviderError
from app.services.providers.base import ChatDelta, Usage
from tests.conftest import csrf_headers, register


class FakeStreamingProvider:
    async def stream_chat(self, messages, model, *, max_tokens, temperature) -> AsyncIterator[ChatDelta]:
        yield ChatDelta(text="Project Polaris is ")
        yield ChatDelta(text="a **demo** programme.")
        yield ChatDelta(usage=Usage(input_tokens=12, output_tokens=8), done=True)


class FailingProvider:
    async def stream_chat(self, messages, model, *, max_tokens, temperature) -> AsyncIterator[ChatDelta]:
        if False:
            yield ChatDelta(text="")
        raise ProviderError("The provider rejected this API key.", code="provider_auth_failed")


async def _conversation(client, title: str = "Test") -> str:
    workspaces = (await client.get("/api/v1/workspaces")).json()
    response = await client.post(
        f"/api/v1/workspaces/{workspaces[0]['id']}/conversations",
        json={"title": title},
        headers=csrf_headers(client),
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def test_chat_stream_persists_answer_and_usage(client, monkeypatch) -> None:
    monkeypatch.setattr("app.services.chat.build_provider", lambda *args, **kwargs: FakeStreamingProvider())
    await register(client)
    conversation_id = await _conversation(client)

    response = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={"content": "What is Project Polaris?", "provider": "ollama", "model": "test-model"},
        headers=csrf_headers(client),
    )
    assert response.status_code == 200, response.text
    assert "event: delta" in response.text
    assert "event: done" in response.text
    assert "Project Polaris is" in response.text

    detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
    roles = [message["role"] for message in detail["messages"]]
    assert roles == ["user", "assistant"]
    assert "demo" in detail["messages"][1]["content"]
    assert detail["messages"][1]["usage"]["input_tokens"] == 12

    usage = (await client.get("/api/v1/usage/summary")).json()
    assert usage["requests"] == 1
    assert usage["estimated_requests"] == 0
    assert usage["input_tokens"] == 12


async def test_chat_provider_error_is_not_persisted(client, monkeypatch) -> None:
    monkeypatch.setattr("app.services.chat.build_provider", lambda *args, **kwargs: FailingProvider())
    await register(client)
    conversation_id = await _conversation(client)

    response = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={"content": "Hello", "provider": "ollama", "model": "test-model"},
        headers=csrf_headers(client),
    )
    assert response.status_code == 200
    assert "event: error" in response.text
    assert "provider_auth_failed" in response.text

    detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
    assert detail["messages"] == []
    assert (await client.get("/api/v1/usage/summary")).json()["requests"] == 0


async def test_chat_stream_summarizes_conversation_memory(client, application, monkeypatch) -> None:
    monkeypatch.setattr("app.services.chat.build_provider", lambda *args, **kwargs: FakeStreamingProvider())
    await register(client)
    workspace_id = (await client.get("/api/v1/workspaces")).json()[0]["id"]
    conversation_id = await _conversation(client)
    application.state.settings.agent_conversation_summary_every = 2
    try:
        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": "What is Project Polaris?", "provider": "ollama", "model": "test-model"},
            headers=csrf_headers(client),
        )
        assert response.status_code == 200, response.text
        assert "event: done" in response.text
    finally:
        application.state.settings.agent_conversation_summary_every = 20

    summaries = await client.get(
        f"/api/v1/agents/memories?workspace_id={workspace_id}"
        f"&scope=conversation&kind=summary&conversation_id={conversation_id}"
    )
    assert summaries.status_code == 200, summaries.text
    rows = summaries.json()
    assert len(rows) == 1
    assert "What is Project Polaris?" in rows[0]["content"]
    assert rows[0]["source"] == "summary"


async def test_chat_requires_configured_provider(client) -> None:
    await register(client)
    conversation_id = await _conversation(client)
    response = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={"content": "Hello", "provider": "openai", "model": "gpt-4o-mini"},
        headers=csrf_headers(client),
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "provider_not_configured"
