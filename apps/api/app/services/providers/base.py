"""Provider adapter contract."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import httpx

from app.errors import ProviderError


@dataclass(frozen=True)
class ChatMessage:
    role: str
    content: str


@dataclass(frozen=True)
class Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True)
class ChatDelta:
    text: str = ""
    usage: Usage | None = None
    done: bool = False


@dataclass(frozen=True)
class ModelInfo:
    id: str
    label: str


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    label: str
    kind: str
    default_base_url: str
    requires_key: bool = True
    docs_url: str = ""
    models: tuple[str, ...] = field(default_factory=tuple)
    default_model: str = ""


def friendly_http_error(response: httpx.Response, provider: str) -> ProviderError:
    status = response.status_code
    body = response.text[:500] if response.text else ""
    if status in (401, 403):
        return ProviderError(
            "The provider rejected this API key. Check the key and try again.",
            code="provider_auth_failed",
        )
    if status == 429:
        return ProviderError(
            "The provider is rate limiting requests. Try again shortly.",
            code="provider_rate_limited",
            retryable=True,
        )
    if status >= 500:
        return ProviderError(
            "The provider is temporarily unavailable. Try again shortly.",
            code="provider_unavailable",
            retryable=True,
        )
    if status == 404:
        return ProviderError(
            "The provider endpoint or model was not found.",
            code="provider_not_found",
            status_code=502,
        )
    if status == 400 and ("max_completion_tokens" in body or "max_tokens" in body):
        return ProviderError(
            "The provider rejected the token limit for this model.",
            code="provider_invalid_parameters",
        )
    return ProviderError(
        f"{provider} rejected the request (HTTP {status}).",
        code="provider_bad_request",
    )


class ChatProvider(ABC):
    name: str
    provider_label: str

    def __init__(self, api_key: str | None, base_url: str, timeout: float = 90.0) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout, connect=10.0),
            headers={"User-Agent": "Telvyn/0.1"},
        )

    @abstractmethod
    async def validate_key(self) -> None:
        """Perform a real, cheap provider call. Raise ProviderError on failure."""

    @abstractmethod
    async def list_models(self) -> list[ModelInfo]:
        """Return models visible to this credential, or a static list."""

    @abstractmethod
    def stream_chat(
        self,
        messages: list[ChatMessage],
        model: str,
        *,
        max_tokens: int,
        temperature: float,
    ) -> AsyncIterator[ChatDelta]:
        """Yield text deltas and a final usage delta."""
