from __future__ import annotations

from collections.abc import AsyncIterator

import httpx

from app.services.providers.base import ChatDelta, Usage
from tests.conftest import csrf_headers, register

RUNBOOK = b"""# Deployment Runbook

## Migrations

Run `alembic upgrade head` before starting a new API image. The migration
adds the pgvector extension and creates the chunks table.

## Backups

Back up Postgres nightly with pg_dump and encrypt the archive with age.
"""


class KnowledgeAwareProvider:
    def __init__(self) -> None:
        self.seen_messages: list[str] = []

    async def stream_chat(self, messages, model, *, max_tokens, temperature) -> AsyncIterator[ChatDelta]:
        self.seen_messages = [message.content for message in messages]
        yield ChatDelta(text="Run `alembic upgrade head` before deploying [1].")
        yield ChatDelta(usage=Usage(input_tokens=20, output_tokens=9), done=True)


async def _setup_workspace_with_document(client: httpx.AsyncClient) -> tuple[str, str]:
    await register(client)
    workspaces = (await client.get("/api/v1/workspaces")).json()
    workspace_id = workspaces[0]["id"]
    uploaded = await client.post(
        f"/api/v1/workspaces/{workspace_id}/documents",
        files={"file": ("runbook.md", RUNBOOK, "text/markdown")},
        headers=csrf_headers(client),
    )
    assert uploaded.status_code == 201, uploaded.text
    conversation = await client.post(
        f"/api/v1/workspaces/{workspace_id}/conversations",
        json={"title": "Deploy question"},
        headers=csrf_headers(client),
    )
    assert conversation.status_code == 201, conversation.text
    return workspace_id, conversation.json()["id"]


async def test_chat_injects_knowledge_and_persists_citations(client, monkeypatch) -> None:
    provider = KnowledgeAwareProvider()
    monkeypatch.setattr("app.services.chat.build_provider", lambda *args, **kwargs: provider)
    _workspace_id, conversation_id = await _setup_workspace_with_document(client)

    response = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={
            "content": "How do I run migrations before a deploy?",
            "provider": "ollama",
            "model": "test-model",
        },
        headers=csrf_headers(client),
    )
    assert response.status_code == 200, response.text
    assert "event: done" in response.text
    assert any("Knowledge context retrieved" in text for text in provider.seen_messages)

    detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
    assistant = detail["messages"][-1]
    assert assistant["role"] == "assistant"
    assert assistant["citations"]
    assert assistant["citations"][0]["document_title"] == "runbook"
    assert "alembic" in assistant["citations"][0]["snippet"].lower()


async def test_chat_without_knowledge_has_no_citations(client, monkeypatch) -> None:
    provider = KnowledgeAwareProvider()
    monkeypatch.setattr("app.services.chat.build_provider", lambda *args, **kwargs: provider)
    _workspace_id, conversation_id = await _setup_workspace_with_document(client)

    response = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={
            "content": "How do I run migrations before a deploy?",
            "provider": "ollama",
            "model": "test-model",
            "use_knowledge": False,
        },
        headers=csrf_headers(client),
    )
    assert response.status_code == 200, response.text
    assert not any("Knowledge context retrieved" in text for text in provider.seen_messages)

    detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
    assert not detail["messages"][-1]["citations"]
