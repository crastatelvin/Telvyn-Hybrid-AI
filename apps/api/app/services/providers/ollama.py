"""Ollama adapter for fully local inference."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from app.errors import ProviderError
from app.services.providers.base import (
    ChatDelta,
    ChatMessage,
    ChatProvider,
    CompletionResult,
    ModelInfo,
    ToolCall,
    Usage,
    friendly_http_error,
    parse_tool_arguments,
)


class OllamaProvider(ChatProvider):
    supports_tools = True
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

    async def complete_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model: str,
        *,
        max_tokens: int,
        temperature: float,
    ) -> CompletionResult:
        converted: list[dict[str, Any]] = []
        for message in messages:
            role = message.get("role")
            content = message.get("content") or ""
            if role == "assistant":
                row: dict[str, Any] = {"role": "assistant", "content": content}
                tool_calls = message.get("tool_calls") or []
                if tool_calls:
                    row["tool_calls"] = [
                        {
                            "function": {
                                "name": call["name"],
                                "arguments": call.get("arguments") or {},
                            }
                        }
                        for call in tool_calls
                    ]
                converted.append(row)
            elif role == "tool":
                converted.append(
                    {
                        "role": "tool",
                        "content": content,
                        "tool_name": message.get("name") or "",
                    }
                )
            else:
                converted.append({"role": role or "user", "content": content})
        payload: dict[str, Any] = {
            "model": model,
            "messages": converted,
            "stream": False,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        if tools:
            payload["tools"] = tools
        async with self._client() as client:
            response = await client.post(f"{self.base_url}/api/chat", json=payload)
            if response.status_code >= 400:
                raise friendly_http_error(response, self.provider_label)
            data = response.json()
        if data.get("error"):
            raise ProviderError(
                "Ollama could not complete the request. Check that the model is pulled.",
                code="provider_error",
            )
        message = data.get("message") or {}
        tool_calls: list[ToolCall] = []
        for raw in message.get("tool_calls") or []:
            function = raw.get("function") if isinstance(raw, dict) else None
            if not isinstance(function, dict):
                continue
            name = function.get("name")
            if not isinstance(name, str) or not name:
                continue
            tool_calls.append(
                ToolCall(
                    id=str(raw.get("id") or f"call_{uuid.uuid4().hex[:12]}"),
                    name=name,
                    arguments=parse_tool_arguments(function.get("arguments")),
                )
            )
        usage = Usage(
            input_tokens=data.get("prompt_eval_count"),
            output_tokens=data.get("eval_count"),
        )
        return CompletionResult(
            content=str(message.get("content") or ""),
            tool_calls=tool_calls,
            usage=usage,
            finish_reason=data.get("done_reason"),
        )
