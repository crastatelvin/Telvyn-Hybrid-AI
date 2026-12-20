"""Anthropic Messages API adapter."""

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

_ANTHROPIC_VERSION = "2023-06-01"


class AnthropicProvider(ChatProvider):
    supports_tools = True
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

    async def complete_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model: str,
        *,
        max_tokens: int,
        temperature: float,
    ) -> CompletionResult:
        system_parts: list[str] = []
        conversation: list[dict[str, Any]] = []
        for message in messages:
            role = message.get("role")
            content = message.get("content") or ""
            if role == "system":
                if content:
                    system_parts.append(content)
                continue
            if role == "assistant":
                blocks: list[dict[str, Any]] = []
                if content:
                    blocks.append({"type": "text", "text": content})
                for call in message.get("tool_calls") or []:
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": call["id"],
                            "name": call["name"],
                            "input": call.get("arguments") or {},
                        }
                    )
                if not blocks:
                    blocks.append({"type": "text", "text": ""})
                conversation.append({"role": "assistant", "content": blocks})
            elif role == "tool":
                block = {
                    "type": "tool_result",
                    "tool_use_id": message.get("tool_call_id") or "",
                    "content": content,
                }
                last = conversation[-1] if conversation else None
                if (
                    last is not None
                    and last["role"] == "user"
                    and isinstance(last["content"], list)
                    and all(item.get("type") == "tool_result" for item in last["content"])
                ):
                    last["content"].append(block)
                else:
                    conversation.append({"role": "user", "content": [block]})
            else:
                conversation.append({"role": "user", "content": content})
        if not conversation or conversation[0]["role"] != "user":
            conversation.insert(0, {"role": "user", "content": "Continue."})

        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": conversation,
        }
        if system_parts:
            payload["system"] = "\n\n".join(system_parts)
        if tools:
            payload["tools"] = [
                {
                    "name": tool["function"]["name"],
                    "description": tool["function"].get("description", ""),
                    "input_schema": tool["function"].get("parameters") or {"type": "object"},
                }
                for tool in tools
            ]
        async with self._client() as client:
            response = await client.post(
                f"{self.base_url}/v1/messages", headers=self._headers(), json=payload
            )
            if response.status_code >= 400:
                raise friendly_http_error(response, self.provider_label)
            data = response.json()
        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        for block in data.get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and block.get("text"):
                text_parts.append(block["text"])
            elif block.get("type") == "tool_use":
                tool_calls.append(
                    ToolCall(
                        id=str(block.get("id") or f"toolu_{uuid.uuid4().hex[:12]}"),
                        name=str(block.get("name") or ""),
                        arguments=parse_tool_arguments(block.get("input")),
                    )
                )
        usage_raw = data.get("usage") or {}
        usage = Usage(
            input_tokens=usage_raw.get("input_tokens"),
            output_tokens=usage_raw.get("output_tokens"),
        )
        return CompletionResult(
            content="".join(text_parts),
            tool_calls=[call for call in tool_calls if call.name],
            usage=usage,
            finish_reason=data.get("stop_reason"),
        )
