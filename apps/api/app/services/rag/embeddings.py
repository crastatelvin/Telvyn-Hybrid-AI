"""Text embeddings.

Default provider is a local Ollama embedding model (no paid API). A
deterministic lexical hashing embedder is available as an explicit fallback
for offline development/tests; when it is used the embedding model name
records that fact, so vectors are never silently passed off as semantic.

BYOK embedding providers (OpenAI, Azure, Gemini, Cohere, Voyage, Jina,
Mistral) resolve the caller's encrypted credential per organization/workspace
via :func:`build_embedder`. Vectors longer than the deployment dimension are
truncated and renormalized (Matryoshka-style) with a warning; shorter vectors
are rejected because dimensions cannot be invented.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import uuid
from dataclasses import dataclass
from typing import Literal

import httpx
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.errors import AppError, ProviderError
from app.models import ProviderCredential
from app.services.crypto import SecretBox, SecretBoxError
from app.services.providers.azure import normalize_azure_base_url

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[a-z0-9]+")
InputType = Literal["document", "query"]


@dataclass(frozen=True)
class EmbeddingResult:
    vectors: list[list[float]]
    model: str
    provider: str


@dataclass(frozen=True)
class EmbeddingSpec:
    provider: str
    label: str
    kind: str  # ollama | openai | azure | gemini | cohere | voyage | jina
    default_base_url: str
    default_model: str


EMBEDDING_PROVIDERS: dict[str, EmbeddingSpec] = {
    "ollama": EmbeddingSpec("ollama", "Ollama (local)", "ollama", "http://localhost:11434", "nomic-embed-text"),
    "openai": EmbeddingSpec("openai", "OpenAI", "openai", "https://api.openai.com/v1", "text-embedding-3-small"),
    "azure": EmbeddingSpec("azure", "Azure OpenAI", "azure", "", "text-embedding-3-small"),
    "gemini": EmbeddingSpec(
        "gemini",
        "Google Gemini",
        "gemini",
        "https://generativelanguage.googleapis.com/v1beta",
        "text-embedding-004",
    ),
    "cohere": EmbeddingSpec("cohere", "Cohere", "cohere", "https://api.cohere.com/v2", "embed-multilingual-v3.0"),
    "voyage": EmbeddingSpec("voyage", "Voyage AI", "voyage", "https://api.voyageai.com/v1", "voyage-3"),
    "jina": EmbeddingSpec("jina", "Jina AI", "jina", "https://api.jina.ai/v1", "jina-embeddings-v3"),
    "mistral": EmbeddingSpec("mistral", "Mistral", "openai", "https://api.mistral.ai/v1", "mistral-embed"),
}


def _normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0:
        return vector
    return [value / norm for value in vector]


class HashEmbedder:
    """Feature-hashing embedder over word unigrams/bigrams. Deterministic."""

    name = "hash"

    def __init__(self, dim: int) -> None:
        self.dim = dim
        self.model = f"hash-lexical-{dim}"

    def embed_sync(self, texts: list[str]) -> list[list[float]]:
        results: list[list[float]] = []
        for text in texts:
            tokens = _TOKEN_RE.findall(text.lower())
            vector = [0.0] * self.dim
            features = tokens + [f"{left} {right}" for left, right in zip(tokens, tokens[1:], strict=False)]
            for feature in features:
                digest = hashlib.md5(feature.encode("utf-8")).digest()  # noqa: S324 - hashing features, not security
                index = int.from_bytes(digest[:4], "little") % self.dim
                sign = 1.0 if digest[4] % 2 == 0 else -1.0
                vector[index] += sign
            results.append(_normalize(vector))
        return results

    async def embed_texts(self, texts: list[str], input_type: InputType = "document") -> list[list[float]]:
        return self.embed_sync(texts)


class OllamaEmbedder:
    name = "ollama"

    def __init__(
        self,
        base_url: str,
        model: str,
        timeout: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.transport = transport

    def _client(self) -> httpx.AsyncClient:
        kwargs: dict[str, object] = {"timeout": httpx.Timeout(self.timeout, connect=10.0)}
        if self.transport is not None:
            kwargs["transport"] = self.transport
        return httpx.AsyncClient(**kwargs)  # type: ignore[arg-type]

    async def embed_texts(self, texts: list[str], input_type: InputType = "document") -> list[list[float]]:
        async with self._client() as client:
            response = await client.post(f"{self.base_url}/api/embed", json={"model": self.model, "input": texts})
            if response.status_code == 404:
                # Older Ollama versions expose a per-text endpoint instead.
                vectors: list[list[float]] = []
                for text in texts:
                    single = await client.post(
                        f"{self.base_url}/api/embeddings", json={"model": self.model, "prompt": text}
                    )
                    if single.status_code >= 400:
                        raise ProviderError(
                            "The local embedding model is unavailable.",
                            code="embedding_unavailable",
                            retryable=True,
                        )
                    vectors.append([float(value) for value in single.json().get("embedding", [])])
                return vectors
            if response.status_code >= 400:
                raise ProviderError(
                    "The local embedding model is unavailable. Pull the model in the Ollama service.",
                    code="embedding_unavailable",
                    retryable=True,
                )
            payload = response.json()
            rows = payload.get("embeddings", []) if isinstance(payload, dict) else []
            return [[float(value) for value in row] for row in rows if isinstance(row, list)]


def _sorted_embeddings(payload: dict) -> list[list[float]]:
    rows = payload.get("data") or []
    indexed = []
    for position, row in enumerate(rows):
        if isinstance(row, dict) and isinstance(row.get("embedding"), list):
            indexed.append((int(row.get("index", position)), [float(v) for v in row["embedding"]]))
    indexed.sort(key=lambda item: item[0])
    return [vector for _, vector in indexed]


class OpenAICompatEmbedder:
    """OpenAI-style /embeddings (OpenAI, Mistral, and compatible gateways)."""

    name = "openai"

    def __init__(
        self,
        base_url: str,
        api_key: str | None,
        model: str,
        timeout: float,
        *,
        dimensions: int | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.dimensions = dimensions
        self.transport = transport

    def _client(self) -> httpx.AsyncClient:
        kwargs: dict[str, object] = {"timeout": httpx.Timeout(self.timeout, connect=10.0)}
        if self.transport is not None:
            kwargs["transport"] = self.transport
        return httpx.AsyncClient(**kwargs)  # type: ignore[arg-type]

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _url(self) -> str:
        return f"{self.base_url}/embeddings"

    def _body(self, texts: list[str]) -> dict:
        body: dict = {"model": self.model, "input": texts}
        if self.dimensions and self.model.startswith("text-embedding-3"):
            body["dimensions"] = self.dimensions
        return body

    async def embed_texts(self, texts: list[str], input_type: InputType = "document") -> list[list[float]]:
        async with self._client() as client:
            response = await client.post(self._url(), headers=self._headers(), json=self._body(texts))
            if response.status_code >= 400:
                raise ProviderError(
                    "The embedding provider rejected the request. Check the key and model.",
                    code="embedding_failed",
                    retryable=response.status_code >= 500,
                )
            payload = response.json()
        return _sorted_embeddings(payload if isinstance(payload, dict) else {})


class AzureEmbedder(OpenAICompatEmbedder):
    name = "azure"

    def __init__(
        self,
        base_url: str,
        api_key: str | None,
        model: str,
        timeout: float,
        *,
        api_version: str = "2024-10-21",
        **kwargs,
    ) -> None:
        super().__init__(normalize_azure_base_url(base_url), api_key, model, timeout, **kwargs)
        self.api_version = api_version

    def _headers(self) -> dict[str, str]:
        return {"api-key": self.api_key or "", "Content-Type": "application/json"}

    def _url(self) -> str:
        return f"{self.base_url}/openai/deployments/{self.model}/embeddings?api-version={self.api_version}"


class GeminiEmbedder:
    name = "gemini"

    def __init__(
        self,
        base_url: str,
        api_key: str | None,
        model: str,
        timeout: float,
        *,
        dimensions: int | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.dimensions = dimensions
        self.transport = transport

    async def embed_texts(self, texts: list[str], input_type: InputType = "document") -> list[list[float]]:
        requests = []
        for text in texts:
            item: dict = {
                "model": f"models/{self.model}",
                "content": {"parts": [{"text": text}]},
            }
            if self.dimensions:
                item["outputDimensionality"] = self.dimensions
            requests.append(item)
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["x-goog-api-key"] = self.api_key
        kwargs: dict[str, object] = {"timeout": httpx.Timeout(self.timeout, connect=10.0), "headers": headers}
        if self.transport is not None:
            kwargs["transport"] = self.transport
        async with httpx.AsyncClient(**kwargs) as client:  # type: ignore[arg-type]
            response = await client.post(
                f"{self.base_url}/models/{self.model}:batchEmbedContents", json={"requests": requests}
            )
            if response.status_code >= 400:
                raise ProviderError(
                    "The embedding provider rejected the request. Check the key and model.",
                    code="embedding_failed",
                    retryable=response.status_code >= 500,
                )
            payload = response.json()
        rows = payload.get("embeddings", []) if isinstance(payload, dict) else []
        return [[float(v) for v in row.get("values", [])] for row in rows if isinstance(row, dict)]


class CohereEmbedder:
    name = "cohere"

    def __init__(
        self,
        base_url: str,
        api_key: str | None,
        model: str,
        timeout: float,
        *,
        dimensions: int | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.dimensions = dimensions
        self.transport = transport

    async def embed_texts(self, texts: list[str], input_type: InputType = "document") -> list[list[float]]:
        body: dict = {
            "model": self.model,
            "texts": texts,
            "input_type": "search_query" if input_type == "query" else "search_document",
            "truncate": "END",
        }
        if self.dimensions:
            body["output_dimension"] = self.dimensions
        headers = {"Authorization": f"Bearer {self.api_key or ''}", "Content-Type": "application/json"}
        kwargs: dict[str, object] = {"timeout": httpx.Timeout(self.timeout, connect=10.0), "headers": headers}
        if self.transport is not None:
            kwargs["transport"] = self.transport
        async with httpx.AsyncClient(**kwargs) as client:  # type: ignore[arg-type]
            response = await client.post(f"{self.base_url}/embed", json=body)
            if response.status_code >= 400:
                raise ProviderError(
                    "The embedding provider rejected the request. Check the key and model.",
                    code="embedding_failed",
                    retryable=response.status_code >= 500,
                )
            payload = response.json()
        embeddings = payload.get("embeddings") if isinstance(payload, dict) else None
        if isinstance(embeddings, dict):
            rows = embeddings.get("float") or next(iter(embeddings.values()), [])
        elif isinstance(embeddings, list):
            rows = embeddings
        else:
            rows = []
        return [[float(v) for v in row] for row in rows if isinstance(row, list)]


class VoyageEmbedder:
    name = "voyage"

    def __init__(
        self,
        base_url: str,
        api_key: str | None,
        model: str,
        timeout: float,
        *,
        dimensions: int | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.dimensions = dimensions
        self.transport = transport

    async def embed_texts(self, texts: list[str], input_type: InputType = "document") -> list[list[float]]:
        body: dict = {"model": self.model, "input": texts, "input_type": input_type}
        if self.dimensions:
            body["output_dimension"] = self.dimensions
        headers = {"Authorization": f"Bearer {self.api_key or ''}", "Content-Type": "application/json"}
        kwargs: dict[str, object] = {"timeout": httpx.Timeout(self.timeout, connect=10.0), "headers": headers}
        if self.transport is not None:
            kwargs["transport"] = self.transport
        async with httpx.AsyncClient(**kwargs) as client:  # type: ignore[arg-type]
            response = await client.post(f"{self.base_url}/embeddings", json=body)
            if response.status_code >= 400:
                raise ProviderError(
                    "The embedding provider rejected the request. Check the key and model.",
                    code="embedding_failed",
                    retryable=response.status_code >= 500,
                )
            payload = response.json()
        return _sorted_embeddings(payload if isinstance(payload, dict) else {})


class JinaEmbedder:
    name = "jina"

    def __init__(
        self,
        base_url: str,
        api_key: str | None,
        model: str,
        timeout: float,
        *,
        dimensions: int | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.dimensions = dimensions
        self.transport = transport

    async def embed_texts(self, texts: list[str], input_type: InputType = "document") -> list[list[float]]:
        body: dict = {
            "model": self.model,
            "input": texts,
            "task": "retrieval.query" if input_type == "query" else "retrieval.passage",
        }
        if self.dimensions and self.model.startswith("jina-embeddings-v3"):
            body["dimensions"] = self.dimensions
        headers = {"Authorization": f"Bearer {self.api_key or ''}", "Content-Type": "application/json"}
        kwargs: dict[str, object] = {"timeout": httpx.Timeout(self.timeout, connect=10.0), "headers": headers}
        if self.transport is not None:
            kwargs["transport"] = self.transport
        async with httpx.AsyncClient(**kwargs) as client:  # type: ignore[arg-type]
            response = await client.post(f"{self.base_url}/embeddings", json=body)
            if response.status_code >= 400:
                raise ProviderError(
                    "The embedding provider rejected the request. Check the key and model.",
                    code="embedding_failed",
                    retryable=response.status_code >= 500,
                )
            payload = response.json()
        return _sorted_embeddings(payload if isinstance(payload, dict) else {})


def build_provider_embedder(
    spec: EmbeddingSpec,
    *,
    api_key: str | None,
    base_url: str | None,
    model: str,
    settings: Settings,
):
    """Construct the low-level embedder for a resolved BYOK credential."""
    resolved_base = (base_url or spec.default_base_url).rstrip("/")
    timeout = settings.provider_timeout_seconds
    dimensions = settings.embedding_dim
    if spec.kind == "ollama":
        return OllamaEmbedder(resolved_base or settings.ollama_base_url, model, timeout)
    if spec.kind == "azure":
        return AzureEmbedder(
            resolved_base,
            api_key,
            model,
            timeout,
            dimensions=dimensions,
            api_version=settings.azure_openai_api_version,
        )
    if spec.kind == "gemini":
        return GeminiEmbedder(resolved_base, api_key, model, timeout, dimensions=dimensions)
    if spec.kind == "cohere":
        base = resolved_base
        if base.endswith("/v1"):
            base = base[: -len("/v1")] + "/v2"
        return CohereEmbedder(base, api_key, model, timeout, dimensions=dimensions)
    if spec.kind == "voyage":
        return VoyageEmbedder(resolved_base, api_key, model, timeout, dimensions=dimensions)
    if spec.kind == "jina":
        return JinaEmbedder(resolved_base, api_key, model, timeout, dimensions=dimensions)
    return OpenAICompatEmbedder(resolved_base, api_key, model, timeout, dimensions=dimensions)


async def validate_embedding_credential(
    provider_name: str, api_key: str | None, base_url: str | None, settings: Settings
) -> str:
    """Cheap real validation: embed one short string. Returns the model used."""
    spec = EMBEDDING_PROVIDERS.get(provider_name)
    if spec is None:
        raise AppError(400, "unknown_embedding_provider", f"Unknown embedding provider: {provider_name}")
    model = spec.default_model
    impl = build_provider_embedder(spec, api_key=api_key, base_url=base_url, model=model, settings=settings)
    try:
        await impl.embed_texts(["Telvyn embedding check"], "document")
    except ProviderError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ProviderError(
            "Embedding validation failed. Check the key, base URL, and model.",
            code="embedding_unavailable",
            retryable=True,
        ) from exc
    return model


class Embedder:
    def __init__(
        self,
        settings: Settings,
        *,
        provider_impl: object | None = None,
        provider_name: str | None = None,
        model_name: str | None = None,
    ) -> None:
        self.settings = settings
        self._hash = HashEmbedder(settings.embedding_dim)
        self._ollama = OllamaEmbedder(
            settings.ollama_base_url, settings.embedding_model, settings.provider_timeout_seconds
        )
        self._impl = provider_impl
        self._provider_name = provider_name
        self._model_name = model_name

    @property
    def primary_model(self) -> str:
        if self._model_name:
            return self._model_name
        if self.settings.embedding_provider.lower() == "hash":
            return self._hash.model
        return self.settings.embedding_model

    def _fallback_hash(self, texts: list[str]) -> EmbeddingResult:
        return EmbeddingResult(self._hash.embed_sync(texts), self._hash.model, "hash")

    def _fit_vectors(self, vectors: list[list[float]], expected: int) -> list[list[float]]:
        if len(vectors) != expected:
            raise AppError(502, "embedding_failed", "The embedding model returned an unexpected result count.")
        dim = self.settings.embedding_dim
        fitted: list[list[float]] = []
        truncated = False
        for vector in vectors:
            if len(vector) > dim:
                truncated = True
                fitted.append(_normalize(vector[:dim]))
            elif len(vector) < dim:
                raise AppError(
                    502,
                    "embedding_dimension_mismatch",
                    f"Embedding model produced {len(vector)} dimensions; this deployment is configured "
                    f"for {dim}. Choose a model matching EMBEDDING_DIM, or rebuild the vector column.",
                )
            else:
                fitted.append(vector)
        if truncated:
            logger.warning("embedding vectors truncated to deployment dimension %s (Matryoshka reduction)", dim)
        return fitted

    async def embed_texts(self, texts: list[str], input_type: InputType = "document") -> EmbeddingResult:
        if not texts:
            return EmbeddingResult(vectors=[], model=self.primary_model, provider=self.settings.embedding_provider)
        if self._impl is not None:
            try:
                vectors = await self._impl.embed_texts(texts, input_type)  # type: ignore[attr-defined]
            except Exception as exc:  # noqa: BLE001 - converted to typed error or fallback below
                if self.settings.embedding_fallback.lower() == "hash":
                    logger.warning(
                        "BYOK embedding provider %s failed (%s); using lexical hashing fallback",
                        self._provider_name,
                        type(exc).__name__,
                    )
                    return self._fallback_hash(texts)
                raise AppError(
                    503,
                    "embedding_unavailable",
                    "The configured embedding provider is unavailable. Check the BYOK credential in Settings.",
                    retryable=True,
                ) from exc
            fitted = self._fit_vectors(vectors, len(texts))
            return EmbeddingResult(fitted, self._model_name or self.primary_model, self._provider_name or "byok")

        provider = self.settings.embedding_provider.lower()
        if provider == "hash":
            return EmbeddingResult(self._hash.embed_sync(texts), self._hash.model, "hash")
        if provider not in ("ollama", "") and provider in EMBEDDING_PROVIDERS:
            # A BYOK provider was named in settings but no credential was
            # resolved (legacy construction via get_embedder). Fall back.
            if self.settings.embedding_fallback.lower() == "hash":
                logger.warning(
                    "embedding provider %s named in settings without a resolved credential; using hash fallback",
                    provider,
                )
                return self._fallback_hash(texts)
            raise AppError(
                503,
                "embedding_not_configured",
                f"No {provider} credential is configured. Add one in Settings > Providers.",
                retryable=True,
            )
        try:
            vectors = await self._ollama.embed_texts(texts)
        except Exception as exc:  # noqa: BLE001 - converted to a typed error or fallback below
            if self.settings.embedding_fallback.lower() == "hash":
                logger.warning(
                    "embedding provider failed (%s); using lexical hashing fallback",
                    type(exc).__name__,
                )
                return self._fallback_hash(texts)
            raise AppError(
                503,
                "embedding_unavailable",
                "No embedding model is available. Start Ollama and pull the embedding model, "
                "or set TELVYN_EMBEDDING_PROVIDER=hash for offline development.",
                retryable=True,
            ) from exc
        fitted = self._fit_vectors(vectors, len(texts))
        return EmbeddingResult(fitted, self.settings.embedding_model, "ollama")


def get_embedder(settings: Settings) -> Embedder:
    return Embedder(settings)


async def _resolve_embedding_credential(
    session: AsyncSession, *, org_id: uuid.UUID, workspace_id: uuid.UUID, provider: str
) -> ProviderCredential | None:
    result = await session.execute(
        select(ProviderCredential)
        .where(
            ProviderCredential.org_id == org_id,
            ProviderCredential.provider == provider,
            ProviderCredential.status == "active",
            or_(
                ProviderCredential.workspace_id == workspace_id,
                ProviderCredential.workspace_id.is_(None),
            ),
        )
        .order_by(ProviderCredential.workspace_id.is_(None), ProviderCredential.created_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def build_embedder(
    session: AsyncSession,
    settings: Settings,
    *,
    org_id: uuid.UUID,
    workspace_id: uuid.UUID,
) -> Embedder:
    """Resolve the effective embedder for a workspace.

    Selection: TELVYN_EMBEDDING_PROVIDER naming a BYOK provider resolves that
    workspace/org credential; ``ollama``/``hash`` use the settings-based
    embedder; unknown names fall back to the settings-based embedder.
    """
    provider_name = settings.embedding_provider.lower().strip()
    if provider_name in ("", "ollama", "hash"):
        return Embedder(settings)
    spec = EMBEDDING_PROVIDERS.get(provider_name)
    if spec is None:
        logger.warning("unknown embedding provider %r in settings; using Ollama/hash embedder", provider_name)
        return Embedder(settings)

    credential = await _resolve_embedding_credential(
        session, org_id=org_id, workspace_id=workspace_id, provider=provider_name
    )
    if credential is None:
        if settings.embedding_fallback.lower() == "hash":
            logger.warning("no %s embedding credential for workspace; using hash fallback", provider_name)
            return Embedder(
                settings,
                provider_impl=HashEmbedder(settings.embedding_dim),
                provider_name="hash",
                model_name=HashEmbedder(settings.embedding_dim).model,
            )
        raise AppError(
            503,
            "embedding_not_configured",
            f"No {spec.label} embedding credential is configured. Add one in Settings > Providers.",
            retryable=True,
        )
    try:
        api_key = SecretBox(settings.master_key_bytes).decrypt(
            credential.ciphertext, org_id=str(org_id), provider=provider_name
        )
    except SecretBoxError as exc:
        logger.error("embedding credential decryption failed: %s", type(exc).__name__)
        raise AppError(500, "credential_unreadable", "Stored provider credential could not be read.") from exc

    model = settings.embedding_model
    if model == "nomic-embed-text":
        model = spec.default_model
    impl = build_provider_embedder(
        spec,
        api_key=api_key or None,
        base_url=credential.base_url,
        model=model,
        settings=settings,
    )
    return Embedder(settings, provider_impl=impl, provider_name=provider_name, model_name=model)
