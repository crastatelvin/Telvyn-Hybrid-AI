"""Google Gemini adapter (Generative Language API)."""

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


class GeminiProvider(ChatProvider):
    name = "gemini"
    provider_label = "Google Gemini"

    def __init__(self, api_key: str | None, base_url: str, timeout: float = 90.0) -> None:
        super().__init__(api_key, base_url, timeout)
        if not api_key:
            raise ProviderError("Gemini requires an API key.", code="provider_key_required")

    async def validate_key(self) -> None:
        async with self._client() as client:
            response = await client.get(f"{self.base_url}/models", params={"key": self.api_key})
            if response.status_code >= 400:
                raise friendly_http_error(response, self.provider_label)

    async def list_models(self) -> list[ModelInfo]:
        async with self._client() as client:
            response = await client.get(f"{self.base_url}/models", params={"key": self.api_key})
            if response.status_code >= 400:
                raise friendly_http_error(response, self.provider_label)
            payload = response.json()
        rows = payload.get("models", []) if isinstance(payload, dict) else []
        models: list[ModelInfo] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = row.get("name", "")
            if "generateContent" not in (row.get("supportedGenerationMethods") or []):
                continue
            model_id = name.removeprefix("models/")
            models.append(ModelInfo(id=model_id, label=row.get("displayName", model_id)))
        return models

    @staticmethod
    def _contents(messages: list[ChatMessage]) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        system_text = "\n\n".join(message.content for message in messages if message.role == "system")
        contents: list[dict[str, Any]] = []
        for message in messages:
            if message.role == "system":
                continue
            role = "model" if message.role == "assistant" else "user"
            if contents and contents[-1]["role"] == role:
                contents[-1]["parts"].append({"text": message.content})
            else:
                contents.append({"role": role, "parts": [{"text": message.content}]})
        system = {"parts": [{"text": system_text}]} if system_text else None
        return system, contents

    async def stream_chat(
        self,
        messages: list[ChatMessage],
        model: str,
        *,
        max_tokens: int,
        temperature: float,
    ) -> AsyncIterator[ChatDelta]:
        system, contents = self._contents(messages)
        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "maxOutputTokens": max_tokens,
                "temperature": temperature,
            },
        }
        if system:
            payload["systemInstruction"] = system
        model_path = model if model.startswith("models/") else f"models/{model}"
        usage = Usage()
        async with self._client() as client:
            async with client.stream(
                "POST",
                f"{self.base_url}/{model_path}:streamGenerateContent",
                params={"alt": "sse", "key": self.api_key},
                json=payload,
            ) as response:
                if response.status_code >= 400:
                    await response.aread()
                    raise friendly_http_error(response, self.provider_label)
                async for line in response.aiter_lines():
                    line = line.strip()
                    if not line.startswith("data:"):
                        continue
                    try:
                        chunk = json.loads(line[5:].strip())
                    except json.JSONDecodeError:
                        continue
                    if "error" in chunk:
                        message = (chunk.get("error") or {}).get("message", "Gemini returned an error.")
                        raise ProviderError(message, code="provider_error")
                    for candidate in chunk.get("candidates") or []:
                        for part in (candidate.get("content") or {}).get("parts") or []:
                            if part.get("text"):
                                yield ChatDelta(text=part["text"])
                        if candidate.get("finishReason") == "SAFETY":
                            raise ProviderError(
                                "Gemini blocked the response for safety reasons.",
                                code="provider_content_blocked",
                            )
                    metadata = chunk.get("usageMetadata") or {}
                    if metadata:
                        usage = Usage(
                            input_tokens=metadata.get("promptTokenCount"),
                            output_tokens=metadata.get("candidatesTokenCount"),
                        )
        yield ChatDelta(usage=usage, done=True)
