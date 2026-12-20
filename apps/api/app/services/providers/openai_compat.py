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
    CompletionResult,
    ModelInfo,
    ToolCall,
    Usage,
    friendly_http_error,
    parse_tool_arguments,
)


def openai_tool_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert neutral agent messages into OpenAI chat-completions messages."""
    converted: list[dict[str, Any]] = []
    for message in messages:
        role = message.get("role")
        content = message.get("content") or ""
        if role == "assistant":
            tool_calls = message.get("tool_calls") or []
            row: dict[str, Any] = {"role": "assistant", "content": content or None}
            if tool_calls:
                row["tool_calls"] = [
                    {
                        "id": call["id"],
                        "type": "function",
                        "function": {
                            "name": call["name"],
                            "arguments": json.dumps(call.get("arguments") or {}),
                        },
                    }
                    for call in tool_calls
                ]
            elif not content:
                row["content"] = ""
            converted.append(row)
        elif role == "tool":
            converted.append(
                {
                    "role": "tool",
                    "tool_call_id": message.get("tool_call_id") or "",
                    "content": content,
                }
            )
        else:
            converted.append({"role": role or "user", "content": content})
    return converted


def parse_openai_completion(payload: dict[str, Any]) -> CompletionResult:
    """Parse an OpenAI-compatible chat completion response."""
    choices = payload.get("choices") or []
    message = (choices[0].get("message") or {}) if choices else {}
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") for part in content if isinstance(part, dict)
        )
    if not isinstance(content, str):
        content = ""
    tool_calls: list[ToolCall] = []
    for index, raw in enumerate(message.get("tool_calls") or []):
        if not isinstance(raw, dict):
            continue
        function = raw.get("function") or {}
        name = function.get("name")
        if not isinstance(name, str) or not name:
            continue
        tool_calls.append(
            ToolCall(
                id=str(raw.get("id") or f"call_{index}"),
                name=name,
                arguments=parse_tool_arguments(function.get("arguments")),
            )
        )
    usage_raw = payload.get("usage") or {}
    usage = None
    if usage_raw:
        usage = Usage(
            input_tokens=usage_raw.get("prompt_tokens"),
            output_tokens=usage_raw.get("completion_tokens"),
        )
    finish_reason = choices[0].get("finish_reason") if choices else None
    return CompletionResult(
        content=content, tool_calls=tool_calls, usage=usage, finish_reason=finish_reason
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
    supports_tools = True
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
            "stream": False,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        async with self._client() as client:
            response = await client.post(
                f"{self.base_url}/chat/completions",
                headers=self._headers(),
                json=payload,
            )
            if (
                response.status_code == 400
                and ("max_completion_tokens" in response.text or "max_tokens" in response.text)
                and "max_tokens" in payload
            ):
                retry_payload = dict(payload)
                retry_payload["max_completion_tokens"] = retry_payload.pop("max_tokens")
                response = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers=self._headers(),
                    json=retry_payload,
                )
            if response.status_code >= 400:
                raise friendly_http_error(response, self.provider_label)
            data = response.json()
        return parse_openai_completion(data if isinstance(data, dict) else {})
