"""Candidate reranking.

Default is a local lexical reranker (term coverage/TF, phrase, heading and
title boosts). BYOK provider rerankers (Cohere, Voyage, Jina) resolve the
caller's encrypted credential per workspace; any provider failure falls back
to the lexical scorer inside retrieval, so reranking can never break search.
"""

from __future__ import annotations

import logging
import math
import re
import uuid
from dataclasses import dataclass
from typing import Protocol

import httpx
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.errors import AppError, ProviderError
from app.models import ProviderCredential
from app.services.crypto import SecretBox, SecretBoxError

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "is", "are", "was", "were",
    "for", "on", "with", "how", "what", "why", "when", "where", "do", "does",
}


def tokenize(text: str) -> list[str]:
    return [token for token in _TOKEN_RE.findall(text.lower()) if len(token) > 1 and token not in _STOPWORDS]


def lexical_score(
    query_tokens: list[str], content: str, heading_path: list[str], document_title: str
) -> float:
    if not query_tokens:
        return 0.0
    content_tokens = _TOKEN_RE.findall(content.lower())
    if not content_tokens:
        return 0.0
    counts: dict[str, int] = {}
    for token in content_tokens:
        counts[token] = counts.get(token, 0) + 1
    wanted = set(query_tokens)
    matched = wanted & set(counts)
    coverage = len(matched) / max(1, len(wanted))
    tf = sum(1.0 + math.log1p(counts.get(token, 0)) for token in wanted if token in counts)
    tf_norm = tf / (1.0 + math.log1p(len(content_tokens)))
    score = coverage * 2.0 + tf_norm
    phrase = " ".join(query_tokens)
    if len(query_tokens) > 1 and phrase in content.lower():
        score += 1.5
    heading_text = " ".join(heading_path).lower()
    title_text = document_title.lower()
    for token in wanted:
        if token in heading_text:
            score += 0.4
        if token in title_text:
            score += 0.3
    return score


@dataclass(frozen=True)
class RerankCandidate:
    text: str
    title: str = ""
    heading_path: list[str] | None = None


class Reranker(Protocol):
    name: str

    async def rerank_scores(self, query: str, candidates: list[RerankCandidate]) -> list[float]: ...


class LexicalReranker:
    name = "lexical"

    async def rerank_scores(self, query: str, candidates: list[RerankCandidate]) -> list[float]:
        query_tokens = tokenize(query)
        return [
            lexical_score(query_tokens, candidate.text, candidate.heading_path or [], candidate.title)
            for candidate in candidates
        ]


@dataclass(frozen=True)
class RerankSpec:
    provider: str
    label: str
    default_base_url: str
    default_model: str


RERANK_PROVIDERS: dict[str, RerankSpec] = {
    "cohere": RerankSpec("cohere", "Cohere", "https://api.cohere.com/v2", "rerank-multilingual-v3.0"),
    "voyage": RerankSpec("voyage", "Voyage AI", "https://api.voyageai.com/v1", "rerank-2"),
    "jina": RerankSpec("jina", "Jina AI", "https://api.jina.ai/v1", "jina-reranker-v2-base-multilingual"),
}


def scores_from_results(rows: list, count: int) -> list[float]:
    scores = [0.0] * count
    for row in rows:
        if not isinstance(row, dict):
            continue
        index = row.get("index")
        score = row.get("relevance_score", row.get("score"))
        if isinstance(index, int) and 0 <= index < count and isinstance(score, (int, float)):
            scores[index] = float(score)
    return scores


class _HttpReranker:
    name = "http"

    def __init__(
        self,
        base_url: str,
        api_key: str | None,
        model: str,
        timeout: float,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.transport = transport

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key or ''}", "Content-Type": "application/json"}

    def _body(self, query: str, texts: list[str]) -> dict:
        return {"model": self.model, "query": query, "documents": texts, "top_n": len(texts)}

    async def rerank_scores(self, query: str, candidates: list[RerankCandidate]) -> list[float]:
        if not candidates:
            return []
        texts = [candidate.text for candidate in candidates]
        kwargs: dict[str, object] = {
            "timeout": httpx.Timeout(self.timeout, connect=10.0),
            "headers": self._headers(),
        }
        if self.transport is not None:
            kwargs["transport"] = self.transport
        async with httpx.AsyncClient(**kwargs) as client:  # type: ignore[arg-type]
            response = await client.post(f"{self.base_url}/rerank", json=self._body(query, texts))
            if response.status_code >= 400:
                raise ProviderError(
                    "The rerank provider rejected the request. Check the key and model.",
                    code="rerank_failed",
                    retryable=response.status_code >= 500,
                )
            payload = response.json()
        rows = payload.get("results", []) if isinstance(payload, dict) else []
        return scores_from_results(rows if isinstance(rows, list) else [], len(texts))


class CohereReranker(_HttpReranker):
    name = "cohere"

    def __init__(self, base_url: str, api_key: str | None, model: str, timeout: float, **kwargs) -> None:
        base = base_url.rstrip("/")
        if base.endswith("/v1"):
            base = base[: -len("/v1")] + "/v2"
        super().__init__(base, api_key, model, timeout, **kwargs)


class VoyageReranker(_HttpReranker):
    name = "voyage"


class JinaReranker(_HttpReranker):
    name = "jina"


async def _resolve_rerank_credential(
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


async def build_reranker(
    session: AsyncSession,
    settings: Settings,
    *,
    org_id: uuid.UUID,
    workspace_id: uuid.UUID,
) -> Reranker:
    """Resolve the effective reranker for a workspace.

    TELVYN_RERANK_PROVIDER naming a BYOK provider (cohere/voyage/jina)
    resolves that credential; anything else (or a missing credential) uses
    the local lexical reranker.
    """
    provider_name = settings.rerank_provider.lower().strip()
    if provider_name in ("", "lexical"):
        return LexicalReranker()
    spec = RERANK_PROVIDERS.get(provider_name)
    if spec is None:
        logger.warning("unknown rerank provider %r in settings; using lexical reranker", provider_name)
        return LexicalReranker()

    credential = await _resolve_rerank_credential(
        session, org_id=org_id, workspace_id=workspace_id, provider=provider_name
    )
    if credential is None:
        logger.warning("no %s rerank credential for workspace; using lexical reranker", provider_name)
        return LexicalReranker()
    try:
        api_key = SecretBox(settings.master_key_bytes).decrypt(
            credential.ciphertext, org_id=str(org_id), provider=provider_name
        )
    except SecretBoxError as exc:
        logger.error("rerank credential decryption failed: %s", type(exc).__name__)
        raise AppError(500, "credential_unreadable", "Stored provider credential could not be read.") from exc

    model = settings.rerank_model or spec.default_model
    base_url = credential.base_url or spec.default_base_url
    timeout = settings.provider_timeout_seconds
    if provider_name == "cohere":
        return CohereReranker(base_url, api_key or None, model, timeout)
    if provider_name == "voyage":
        return VoyageReranker(base_url, api_key or None, model, timeout)
    return JinaReranker(base_url, api_key or None, model, timeout)
