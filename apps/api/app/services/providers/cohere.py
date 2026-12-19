"""Cohere v2 chat adapter (NDJSON streaming)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from app.errors import ProviderError
from app.services.providers.base import (
    ChatDelta,
    ChatMessage,
    ChatProvider,
    ModelInfo,
    Usage,
    friendly_http_error,
)


def normalize_cohere_base_url(base_url: str) -> str:
    cleaned = base_url.rstrip("/")
    if cleaned.endswith("/v1"):
        cleaned = cleaned[: -len("/v1")] + "/v2"
    elif not cleaned.endswith("/v2"):
        cleaned = f"{cleaned}/v2"
    return cleaned


def _v1_root(base_url: str) -> str:
    return base_url[: -len("/v2")] if base_url.endswith("/v2") else base_url


def extract_cohere_text(event: dict[str, Any]) -> str:
    """Pull streaming text out of a Cohere v2 stream event, tolerantly."""
    delta = event.get("delta") or {}
    # v2: {"type":"content-delta","delta":{"message":{"content":{"type":"text","text":"..."}}}}
    message = delta.get("message") if isinstance(delta, dict) else None
    if isinstance(message, dict):
        content = message.get("content")
        if isinstance(content, dict) and isinstance(content.get("text"), str):
            return content["text"]
        if isinstance(content, str):
            return content
    # Fallback shapes seen across Cohere API versions.
    if isinstance(delta, dict) and isinstance(delta.get("text"), str):
        return delta["text"]
    return ""


def extract_cohere_usage(event: dict[str, Any]) -> Usage | None:
    delta = event.get("delta") or {}
    usage = delta.get("usage") if isinstance(delta, dict) else None
    if not isinstance(usage, dict):
        return None
    tokens = usage.get("tokens") if isinstance(usage.get("tokens"), dict) else usage
    billed = usage.get("billed_units") if isinstance(usage.get("billed_units"), dict) else None
    source = tokens if tokens else billed or usage
    input_tokens = source.get("input_tokens") or source.get("input") or usage.get("input_tokens")
    output_tokens = source.get("output_tokens") or source.get("output") or usage.get("output_tokens")
    if input_tokens is None and output_tokens is None:
        return None
    return Usage(
        input_tokens=int(input_tokens) if isinstance(input_tokens, (int, float)) else None,
        output_tokens=int(output_tokens) if isinstance(output_tokens, (int, float)) else None,
    )


class CohereProvider(ChatProvider):
    name = "cohere"
    provider_label = "Cohere"

    def __init__(self, api_key: str | None, base_url: str, timeout: float = 90.0) -> None:
        super().__init__(api_key, normalize_cohere_base_url(base_url), timeout)
        if not api_key:
            raise ProviderError("Cohere requires an API key.", code="provider_key_required")

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key or ''}",
            "Content-Type": "application/json",
        }

    async def validate_key(self) -> None:
        async with self._client() as client:
            response = await client.get(f"{_v1_root(self.base_url)}/v1/models", headers=self._headers())
            if response.status_code >= 400:
                raise friendly_http_error(response, self.provider_label)

    async def list_models(self) -> list[ModelInfo]:
        async with self._client() as client:
            response = await client.get(f"{_v1_root(self.base_url)}/v1/models", headers=self._headers())
            if response.status_code >= 400:
                raise friendly_http_error(response, self.provider_label)
            payload = response.json()
        rows = payload.get("models", []) if isinstance(payload, dict) else []
        models: list[ModelInfo] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            model_id = row.get("name") or row.get("id")
            if not isinstance(model_id, str):
                continue
            endpoints = row.get("endpoints")
            if isinstance(endpoints, list) and endpoints and "chat" not in endpoints:
                continue
            models.append(ModelInfo(id=model_id, label=model_id))
        return sorted(models, key=lambda item: item.id)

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
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        usage: Usage | None = None
        async with self._client() as client:
            async with client.stream(
                "POST", f"{self.base_url}/chat", headers=self._headers(), json=payload
            ) as response:
                if response.status_code >= 400:
                    await response.aread()
                    raise friendly_http_error(response, self.provider_label)
                async for line in response.aiter_lines():
                    line = line.strip()
                    if not line or line.startswith(":"):
                        continue
                    if line.startswith("data:"):
                        line = line[5:].strip()
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    delta = event.get("delta") or {}
                    if event.get("type") == "message-end" and delta.get("finish_reason") == "ERROR":
                        raise ProviderError("Cohere could not complete the request.", code="provider_error")
                    text = extract_cohere_text(event)
                    if text:
                        yield ChatDelta(text=text)
                    found = extract_cohere_usage(event)
                    if found:
                        usage = found
        yield ChatDelta(usage=usage, done=True)
