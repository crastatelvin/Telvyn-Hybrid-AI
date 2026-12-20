"""Azure OpenAI adapter.

Azure differs from vanilla OpenAI in three ways: the deployment name goes in
the URL path, authentication uses the ``api-key`` header, and ``api-version``
is a required query parameter. The configured "model" is the deployment name.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote

from app.errors import ProviderError
from app.services.providers.base import (
    ChatDelta,
    ChatMessage,
    ChatProvider,
    CompletionResult,
    ModelInfo,
    Usage,
    friendly_http_error,
)
from app.services.providers.openai_compat import (
    _extract_text,
    _extract_usage,
    openai_tool_messages,
    parse_openai_completion,
)


def normalize_azure_base_url(base_url: str) -> str:
    """Accept a resource endpoint with or without the trailing /openai path."""
    cleaned = base_url.rstrip("/")
    if cleaned.endswith("/openai"):
        cleaned = cleaned[: -len("/openai")]
    return cleaned


class AzureOpenAIProvider(ChatProvider):
    supports_tools = True
    name = "azure"
    provider_label = "Azure OpenAI"

    def __init__(
        self,
        api_key: str | None,
        base_url: str,
        timeout: float = 90.0,
        api_version: str = "2024-10-21",
    ) -> None:
        super().__init__(api_key, normalize_azure_base_url(base_url), timeout)
        self.api_version = api_version
        if not api_key:
            raise ProviderError("Azure OpenAI requires an API key.", code="provider_key_required")
        if not self.base_url:
            raise ProviderError(
                "Azure OpenAI requires a resource endpoint URL.",
                code="provider_base_url_required",
            )

    def _headers(self) -> dict[str, str]:
        return {"api-key": self.api_key or "", "Content-Type": "application/json"}

    def _deployments_url(self) -> str:
        return f"{self.base_url}/openai/deployments?api-version={self.api_version}"

    def _chat_url(self, model: str) -> str:
        deployment = quote(model, safe="")
        return f"{self.base_url}/openai/deployments/{deployment}/chat/completions?api-version={self.api_version}"

    async def validate_key(self) -> None:
        async with self._client() as client:
            response = await client.get(self._deployments_url(), headers=self._headers())
            if response.status_code >= 400:
                raise friendly_http_error(response, self.provider_label)

    async def list_models(self) -> list[ModelInfo]:
        async with self._client() as client:
            response = await client.get(self._deployments_url(), headers=self._headers())
            if response.status_code >= 400:
                raise friendly_http_error(response, self.provider_label)
            payload = response.json()
        rows = payload.get("value", []) if isinstance(payload, dict) else []
        models = []
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get("id"), str):
                models.append(ModelInfo(id=row["id"], label=row["id"]))
        return sorted(models, key=lambda item: item.id)

    async def _stream_once(
        self, model: str, payload: dict[str, Any], *, include_usage: bool
    ) -> AsyncIterator[dict[str, Any]]:
        body = dict(payload)
        if not include_usage:
            body.pop("stream_options", None)
        async with self._client() as client:
            async with client.stream(
                "POST", self._chat_url(model), headers=self._headers(), json=body
            ) as response:
                if response.status_code >= 400:
                    await response.aread()
                    if (
                        response.status_code == 400
                        and include_usage
                        and "stream_options" in response.text
                    ):
                        async for chunk in self._stream_once(model, payload, include_usage=False):
                            yield chunk
                        return
                    raise friendly_http_error(response, self.provider_label)
                async for line in response.aiter_lines():
                    line = line.strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        return
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(chunk, dict):
                        yield chunk

    async def stream_chat(
        self,
        messages: list[ChatMessage],
        model: str,
        *,
        max_tokens: int,
        temperature: float,
    ) -> AsyncIterator[ChatDelta]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": [{"role": message.role, "content": message.content} for message in messages],
            "stream": True,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream_options": {"include_usage": True},
        }
        usage: Usage | None = None
        async for chunk in self._stream_once(model, payload, include_usage=True):
            text = _extract_text(chunk)
            if text:
                yield ChatDelta(text=text)
            found = _extract_usage(chunk)
            if found:
                usage = found
        yield ChatDelta(usage=usage, done=True)

    async def complete_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model: str,
        *,
        max_tokens: int,
        temperature: float,
    ) -> CompletionResult:
        payload: dict[str, Any] = {
            "model": model,
            "messages": openai_tool_messages(messages),
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        async with self._client() as client:
            response = await client.post(
                self._chat_url(model), headers=self._headers(), json=payload
            )
            if response.status_code >= 400:
                raise friendly_http_error(response, self.provider_label)
            data = response.json()
        return parse_openai_completion(data if isinstance(data, dict) else {})
