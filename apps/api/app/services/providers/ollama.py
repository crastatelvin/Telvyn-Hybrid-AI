"""Ollama adapter for fully local inference."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

from app.errors import ProviderError
from app.services.providers.base import (
    ChatDelta,
    ChatMessage,
    ChatProvider,
    ModelInfo,
    Usage,
    friendly_http_error,
)


class OllamaProvider(ChatProvider):
    name = "ollama"
    provider_label = "Ollama"

    async def validate_key(self) -> None:
        async with self._client() as client:
            response = await client.get(f"{self.base_url}/api/tags")
            if response.status_code >= 400:
                raise friendly_http_error(response, self.provider_label)

    async def list_models(self) -> list[ModelInfo]:
        async with self._client() as client:
            response = await client.get(f"{self.base_url}/api/tags")
            if response.status_code >= 400:
                raise friendly_http_error(response, self.provider_label)
            payload = response.json()
        rows = payload.get("models", []) if isinstance(payload, dict) else []
        return [
            ModelInfo(id=row["name"], label=row["name"])
            for row in rows
            if isinstance(row, dict) and isinstance(row.get("name"), str)
        ]

    async def stream_chat(
        self,
        messages: list[ChatMessage],
        model: str,
        *,
        max_tokens: int,
        temperature: float,
    ) -> AsyncIterator[ChatDelta]:
        payload = {
            "model": model,
            "messages": [{"role": message.role, "content": message.content} for message in messages],
            "stream": True,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        usage = Usage()
        async with self._client() as client:
            async with client.stream(
                "POST", f"{self.base_url}/api/chat", json=payload
            ) as response:
                if response.status_code >= 400:
                    await response.aread()
                    raise friendly_http_error(response, self.provider_label)
                async for line in response.aiter_lines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if chunk.get("error"):
                        raise ProviderError(
                            "Ollama could not complete the request. Check that the model is pulled.",
                            code="provider_error",
                        )
                    content = (chunk.get("message") or {}).get("content")
                    if content:
                        yield ChatDelta(text=content)
                    if chunk.get("done"):
                        usage = Usage(
                            input_tokens=chunk.get("prompt_eval_count"),
                            output_tokens=chunk.get("eval_count"),
                        )
                        break
        yield ChatDelta(usage=usage, done=True)
