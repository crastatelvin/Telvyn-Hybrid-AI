"""OpenAI-compatible adapter used by OpenAI, Groq, OpenRouter, Mistral, xAI,
DeepSeek, Together, Fireworks, Perplexity, and custom gateways."""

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


def _extract_text(chunk: dict[str, Any]) -> str:
    choices = chunk.get("choices") or []
    if not choices:
        return ""
    delta = choices[0].get("delta") or {}
    content = delta.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return ""


def _extract_usage(chunk: dict[str, Any]) -> Usage | None:
    usage = chunk.get("usage")
    if not usage:
        return None
    return Usage(
        input_tokens=usage.get("prompt_tokens"),
        output_tokens=usage.get("completion_tokens"),
    )


class OpenAICompatibleProvider(ChatProvider):
    def __init__(
        self,
        api_key: str | None,
        base_url: str,
        *,
        name: str,
        label: str,
        timeout: float = 90.0,
    ) -> None:
        super().__init__(api_key, base_url, timeout)
        self.name = name
        self.provider_label = label

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def validate_key(self) -> None:
        async with self._client() as client:
            response = await client.get(f"{self.base_url}/models", headers=self._headers())
            if response.status_code == 404:
                raise ProviderError(
                    "This endpoint does not expose a model list. Set a custom base URL or use another provider.",
                    code="provider_endpoint_invalid",
                )
            if response.status_code >= 400:
                raise friendly_http_error(response, self.provider_label)

    async def list_models(self) -> list[ModelInfo]:
        async with self._client() as client:
            response = await client.get(f"{self.base_url}/models", headers=self._headers())
            if response.status_code >= 400:
                raise friendly_http_error(response, self.provider_label)
            payload = response.json()
        rows = payload.get("data", []) if isinstance(payload, dict) else []
        models = [
            ModelInfo(id=row["id"], label=row["id"])
            for row in rows
            if isinstance(row, dict) and isinstance(row.get("id"), str)
        ]
        return sorted(models, key=lambda item: item.id)

    async def _request_stream(
        self,
        payload: dict[str, Any],
        *,
        use_max_completion_tokens: bool = False,
        drop_stream_options: bool = False,
    ) -> AsyncIterator[dict[str, Any]]:
        body = dict(payload)
        if drop_stream_options:
            body.pop("stream_options", None)
        if use_max_completion_tokens:
            body["max_completion_tokens"] = body.pop("max_tokens", None)
            body = {key: value for key, value in body.items() if value is not None}
        async with self._client() as client:
            async with client.stream(
                "POST",
                f"{self.base_url}/chat/completions",
                headers=self._headers(),
                json=body,
            ) as response:
                if response.status_code >= 400:
                    await response.aread()
                    text = response.text
                    if response.status_code == 400 and not drop_stream_options and "stream_options" in text:
                        async for chunk in self._request_stream(payload, drop_stream_options=True):
                            yield chunk
                        return
                    if (
                        response.status_code == 400
                        and not use_max_completion_tokens
                        and ("max_completion_tokens" in text or "max_tokens" in text)
                    ):
                        async for chunk in self._request_stream(
                            payload,
                            use_max_completion_tokens=True,
                            drop_stream_options=drop_stream_options,
                        ):
                            yield chunk
                        return
                    raise friendly_http_error(response, self.provider_label)
                async for line in response.aiter_lines():
                    line = line.strip()
                    if not line or line.startswith(":"):
                        continue
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        yield {"__done__": True}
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
        async for chunk in self._request_stream(payload):
            if chunk.get("__done__"):
                break
            text = _extract_text(chunk)
            if text:
                yield ChatDelta(text=text)
            found = _extract_usage(chunk)
            if found:
                usage = found
        yield ChatDelta(usage=usage, done=True)
