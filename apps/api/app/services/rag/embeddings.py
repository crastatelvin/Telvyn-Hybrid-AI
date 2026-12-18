"""Text embeddings.

Default provider is a local Ollama embedding model (no paid API). A
deterministic lexical hashing embedder is available as an explicit fallback
for offline development/tests; when it is used the embedding model name
records that fact, so vectors are never silently passed off as semantic.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
from dataclasses import dataclass

import httpx

from app.config import Settings
from app.errors import AppError, ProviderError

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class EmbeddingResult:
    vectors: list[list[float]]
    model: str
    provider: str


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


class OllamaEmbedder:
    name = "ollama"

    def __init__(self, base_url: str, model: str, timeout: float) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        async with httpx.AsyncClient(timeout=httpx.Timeout(self.timeout, connect=10.0)) as client:
            response = await client.post(
                f"{self.base_url}/api/embed", json={"model": self.model, "input": texts}
            )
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


class Embedder:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._hash = HashEmbedder(settings.embedding_dim)
        self._ollama = OllamaEmbedder(
            settings.ollama_base_url, settings.embedding_model, settings.provider_timeout_seconds
        )

    @property
    def primary_model(self) -> str:
        if self.settings.embedding_provider.lower() == "hash":
            return self._hash.model
        return self.settings.embedding_model

    async def embed_texts(self, texts: list[str]) -> EmbeddingResult:
        if not texts:
            return EmbeddingResult(vectors=[], model=self.primary_model, provider=self.settings.embedding_provider)
        provider = self.settings.embedding_provider.lower()
        if provider == "hash":
            return EmbeddingResult(self._hash.embed_sync(texts), self._hash.model, "hash")
        try:
            vectors = await self._ollama.embed_texts(texts)
        except Exception as exc:  # noqa: BLE001 - converted to a typed error or fallback below
            if self.settings.embedding_fallback.lower() == "hash":
                logger.warning(
                    "embedding provider failed (%s); using lexical hashing fallback",
                    type(exc).__name__,
                )
                return EmbeddingResult(self._hash.embed_sync(texts), self._hash.model, "hash")
            raise AppError(
                503,
                "embedding_unavailable",
                "No embedding model is available. Start Ollama and pull the embedding model, "
                "or set TELVYN_EMBEDDING_PROVIDER=hash for offline development.",
                retryable=True,
            ) from exc
        self._validate(vectors, len(texts))
        return EmbeddingResult(vectors, self.settings.embedding_model, "ollama")

    def _validate(self, vectors: list[list[float]], expected: int) -> None:
        if len(vectors) != expected:
            raise AppError(502, "embedding_failed", "The embedding model returned an unexpected result count.")
        for vector in vectors:
            if len(vector) != self.settings.embedding_dim:
                raise AppError(
                    502,
                    "embedding_dimension_mismatch",
                    f"Embedding model produced {len(vector)} dimensions; this deployment is configured "
                    f"for {self.settings.embedding_dim}. Set EMBEDDING_DIM and rebuild the vector column, "
                    "or choose a matching model.",
                )


def get_embedder(settings: Settings) -> Embedder:
    return Embedder(settings)
