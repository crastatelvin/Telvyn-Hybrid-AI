"""Anthropic Messages API adapter."""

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

_ANTHROPIC_VERSION = "2023-06-01"


class AnthropicProvider(ChatProvider):
    name = "anthropic"
    provider_label = "Anthropic"

    def __init__(self, api_key: str | None, base_url: str, timeout: float = 90.0) -> None:
        super().__init__(api_key, base_url, timeout)
        if not api_key:
            raise ProviderError("Anthropic requires an API key.", code="provider_key_required")

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self.api_key or "",
            "anthropic-version": _ANTHROPIC_VERSION,
            "content-type": "application/json",
        }

    async def validate_key(self) -> None:
        async with self._client() as client:
            response = await client.get(f"{self.base_url}/v1/models", headers=self._headers())
            if response.status_code >= 400:
                raise friendly_http_error(response, self.provider_label)

    async def list_models(self) -> list[ModelInfo]:
        async with self._client() as client:
            response = await client.get(f"{self.base_url}/v1/models", headers=self._headers())
            if response.status_code >= 400:
                raise friendly_http_error(response, self.provider_label)
            payload = response.json()
        rows = payload.get("data", []) if isinstance(payload, dict) else []
        return [
            ModelInfo(id=row["id"], label=row.get("display_name", row["id"]))
            for row in rows
            if isinstance(row, dict) and isinstance(row.get("id"), str)
        ]

    @staticmethod
    def _split_messages(messages: list[ChatMessage]) -> tuple[str, list[dict[str, str]]]:
        system = "\n\n".join(message.content for message in messages if message.role == "system")
        conversation: list[dict[str, str]] = []
        for message in messages:
            if message.role == "system":
                continue
            role = "assistant" if message.role == "assistant" else "user"
            if conversation and conversation[-1]["role"] == role:
                conversation[-1]["content"] += "\n\n" + message.content
            else:
                conversation.append({"role": role, "content": message.content})
        if not conversation or conversation[0]["role"] != "user":
            conversation.insert(0, {"role": "user", "content": "Continue the conversation."})
        return system, conversation

    async def stream_chat(
        self,
        messages: list[ChatMessage],
        model: str,
        *,
        max_tokens: int,
        temperature: float,
    ) -> AsyncIterator[ChatDelta]:
        system, conversation = self._split_messages(messages)
        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": True,
            "messages": conversation,
        }
        if system:
            payload["system"] = system
        usage = Usage()
        async with self._client() as client:
            async with client.stream(
                "POST", f"{self.base_url}/v1/messages", headers=self._headers(), json=payload
            ) as response:
                if response.status_code >= 400:
                    await response.aread()
                    raise friendly_http_error(response, self.provider_label)
                async for line in response.aiter_lines():
                    line = line.strip()
                    if not line.startswith("data:"):
                        continue
                    try:
                        event = json.loads(line[5:].strip())
                    except json.JSONDecodeError:
                        continue
                    event_type = event.get("type")
                    if event_type == "content_block_delta":
                        delta = event.get("delta") or {}
                        if delta.get("type") == "text_delta" and delta.get("text"):
                            yield ChatDelta(text=delta["text"])
                    elif event_type == "message_start":
                        message = event.get("message") or {}
                        usage = Usage(
                            input_tokens=(message.get("usage") or {}).get("input_tokens"),
                            output_tokens=usage.output_tokens,
                        )
                    elif event_type == "message_delta":
                        usage = Usage(
                            input_tokens=usage.input_tokens,
                            output_tokens=(event.get("usage") or {}).get("output_tokens"),
                        )
                    elif event_type == "error":
                        message = (event.get("error") or {}).get("message", "Anthropic returned an error.")
                        raise ProviderError(message, code="provider_error")
                    elif event_type == "message_stop":
                        break
        yield ChatDelta(usage=usage, done=True)
