"""AWS Bedrock adapter via boto3.

Credential format (single BYOK field): ``AWS_ACCESS_KEY_ID:AWS_SECRET_ACCESS_KEY``.
The catalog "base URL" field carries the AWS region (e.g. ``us-east-1``);
a full endpoint URL is also accepted and its region is parsed out.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import urlsplit

from app.errors import ProviderError
from app.services.providers.base import (
    ChatDelta,
    ChatMessage,
    ChatProvider,
    ModelInfo,
    Usage,
)

logger = logging.getLogger(__name__)

_REGION_RE = re.compile(r"^[a-z]{2}-[a-z]+-\d+$")
_TEXT_PROVIDERS = {"Anthropic", "Amazon", "Meta", "Mistral", "Cohere", "AI21 Labs", "Stability AI"}


def split_bedrock_credentials(api_key: str) -> tuple[str, str]:
    access_key, separator, secret_key = api_key.partition(":")
    if not separator or not access_key.strip() or not secret_key.strip():
        raise ProviderError(
            "AWS Bedrock credentials must be ACCESS_KEY_ID:SECRET_ACCESS_KEY.",
            code="provider_key_invalid",
        )
    return access_key.strip(), secret_key.strip()


def parse_bedrock_region(value: str | None, default: str = "us-east-1") -> str:
    candidate = (value or "").strip()
    if not candidate:
        return default
    if _REGION_RE.match(candidate):
        return candidate
    if "://" in candidate or "." in candidate:
        host = urlsplit(candidate if "://" in candidate else f"https://{candidate}").hostname or ""
        for part in host.split("."):
            if _REGION_RE.match(part):
                return part
    return default


def _bedrock_error(exc: Exception) -> ProviderError:
    code = ""
    message = str(exc)
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        error = response.get("Error") or {}
        code = str(error.get("Code") or "")
        message = str(error.get("Message") or message)
    lowered = f"{code} {message}".lower()
    auth_markers = ("accessdenied", "unrecognizedclient", "security token", "signature")
    if any(marker in lowered for marker in auth_markers):
        return ProviderError(
            "AWS rejected the credentials. Check the access key, secret, and Bedrock permissions.",
            code="provider_auth_failed",
        )
    if "throttl" in lowered or "too many requests" in lowered or "rate" in lowered:
        return ProviderError(
            "AWS Bedrock is rate limiting requests. Try again shortly.",
            code="provider_rate_limited",
            retryable=True,
        )
    if "validationexception" in lowered.replace(" ", "") or "validation" in code.lower():
        return ProviderError(
            "Bedrock rejected the request. Check the model ID and that model access is enabled.",
            code="provider_bad_request",
        )
    return ProviderError(
        "AWS Bedrock request failed. Check the region, model access, and credentials.",
        code="provider_unavailable",
        retryable=True,
    )


class BedrockProvider(ChatProvider):
    name = "bedrock"
    provider_label = "AWS Bedrock"

    def __init__(self, api_key: str | None, base_url: str, timeout: float = 90.0) -> None:
        if not api_key:
            raise ProviderError("AWS Bedrock requires credentials.", code="provider_key_required")
        self.access_key, self.secret_key = split_bedrock_credentials(api_key)
        self.region = parse_bedrock_region(base_url)
        # ChatProvider stores api_key/base_url; for Bedrock the meaningful
        # values are the pair above and the region.
        super().__init__(api_key, self.region, timeout)

    def _boto_config(self):
        from botocore.config import Config

        return Config(
            connect_timeout=min(10.0, self.timeout),
            read_timeout=max(1.0, self.timeout),
            retries={"max_attempts": 1},
        )

    def _runtime_client(self):
        import boto3

        return boto3.client(
            "bedrock-runtime",
            region_name=self.region,
            aws_access_key_id=self.access_key,
            aws_secret_access_key=self.secret_key,
            config=self._boto_config(),
        )

    def _management_client(self):
        import boto3

        return boto3.client(
            "bedrock",
            region_name=self.region,
            aws_access_key_id=self.access_key,
            aws_secret_access_key=self.secret_key,
            config=self._boto_config(),
        )

    async def validate_key(self) -> None:
        def _call() -> None:
            self._management_client().list_foundation_models()

        try:
            await asyncio.to_thread(_call)
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001 - mapped below
            raise _bedrock_error(exc) from exc

    async def list_models(self) -> list[ModelInfo]:
        def _call() -> list[ModelInfo]:
            response = self._management_client().list_foundation_models()
            models: list[ModelInfo] = []
            for row in response.get("modelSummaries", []):
                if not isinstance(row, dict):
                    continue
                provider = str(row.get("providerName") or "")
                if provider and provider not in _TEXT_PROVIDERS:
                    continue
                modalities = row.get("outputModalities") or []
                if modalities and "TEXT" not in modalities:
                    continue
                model_id = row.get("modelId")
                if isinstance(model_id, str) and model_id:
                    models.append(ModelInfo(id=model_id, label=model_id))
            return sorted(models, key=lambda item: item.id)

        try:
            return await asyncio.to_thread(_call)
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _bedrock_error(exc) from exc

    @staticmethod
    def _converse_params(messages: list[ChatMessage], *, max_tokens: int, temperature: float) -> dict[str, Any]:
        system_parts = [m.content for m in messages if m.role == "system" and m.content.strip()]
        converse_messages: list[dict[str, Any]] = []
        for message in messages:
            if message.role == "system":
                continue
            role = "assistant" if message.role == "assistant" else "user"
            if converse_messages and converse_messages[-1]["role"] == role:
                converse_messages[-1]["content"].append({"text": message.content})
            else:
                converse_messages.append({"role": role, "content": [{"text": message.content}]})
        if not converse_messages or converse_messages[0]["role"] != "user":
            converse_messages.insert(0, {"role": "user", "content": [{"text": "Continue the conversation."}]})
        params: dict[str, Any] = {
            "messages": converse_messages,
            "inferenceConfig": {"maxTokens": max_tokens, "temperature": temperature},
        }
        if system_parts:
            params["system"] = [{"text": "\n\n".join(system_parts)}]
        return params

    async def stream_chat(
        self,
        messages: list[ChatMessage],
        model: str,
        *,
        max_tokens: int,
        temperature: float,
    ) -> AsyncIterator[ChatDelta]:
        params = self._converse_params(messages, max_tokens=max_tokens, temperature=temperature)
        queue: asyncio.Queue[ChatDelta | Exception] = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def produce() -> None:
            try:
                usage: Usage | None = None
                response = self._runtime_client().converse_stream(modelId=model, **params)
                for event in response.get("stream", []):
                    if "contentBlockDelta" in event:
                        text = (event["contentBlockDelta"].get("delta") or {}).get("text") or ""
                        if text:
                            loop.call_soon_threadsafe(queue.put_nowait, ChatDelta(text=text))
                    elif "metadata" in event:
                        raw_usage = (event["metadata"] or {}).get("usage") or {}
                        if raw_usage:
                            usage = Usage(
                                input_tokens=raw_usage.get("inputTokens"),
                                output_tokens=raw_usage.get("outputTokens"),
                            )
                loop.call_soon_threadsafe(queue.put_nowait, ChatDelta(usage=usage, done=True))
            except Exception as exc:  # noqa: BLE001 - forwarded to the consumer
                loop.call_soon_threadsafe(queue.put_nowait, exc)

        task = asyncio.create_task(asyncio.to_thread(produce))
        try:
            while True:
                item = await queue.get()
                if isinstance(item, Exception):
                    raise _bedrock_error(item) from item
                yield item
                if item.done:
                    break
        finally:
            if not task.done():
                task.cancel()
