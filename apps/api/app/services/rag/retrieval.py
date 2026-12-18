"""Hybrid retrieval: vector + full-text candidates, fused with Reciprocal
Rank Fusion and rescored by a lexical reranker.

Postgres uses pgvector cosine ordering and ``ts_rank`` against the GIN index.
SQLite (tests/dev) computes cosine similarity and lexical scores in Python
over the workspace's chunks, which keeps behaviour identical at small scale.
"""

from __future__ import annotations

import logging
import math
import uuid
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models import Chunk, Document
from app.services.rag.embeddings import Embedder
from app.services.rag.rerank import (
    LexicalReranker,
    RerankCandidate,
    Reranker,
    lexical_score,
    tokenize,
)

logger = logging.getLogger(__name__)

_RRF_K = 60


@dataclass(frozen=True)
class Citation:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    heading_path: list[str]
    page: int | None
    section: str | None
    snippet: str
    score: float
    source_uri: str | None
    vector_rank: int | None = None
    fts_rank: int | None = None


@dataclass
class _Candidate:
    chunk: Chunk
    document_title: str
    source_uri: str | None
    vector_rank: int | None = None
    fts_rank: int | None = None
    vector_score: float = 0.0
    fts_score: float = 0.0
    meta_scores: dict[str, float] = field(default_factory=dict)


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right, strict=False))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return dot / (left_norm * right_norm)


def make_snippet(content: str, query_tokens: list[str], width: int = 360) -> str:
    lowered = content.lower()
    position = -1
    for token in query_tokens:
        found = lowered.find(token)
        if found >= 0 and (position < 0 or found < position):
            position = found
    if position < 0:
        return content[:width].strip()
    start = max(0, position - width // 3)
    end = min(len(content), start + width)
    snippet = content[start:end].strip()
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(content) else ""
    return f"{prefix}{snippet}{suffix}"


async def retrieve(
    session: AsyncSession,
    settings: Settings,
    embedder: Embedder,
    *,
    org_id: uuid.UUID,
    workspace_id: uuid.UUID,
    query: str,
    limit: int = 6,
    candidates: int = 20,
    reranker: Reranker | None = None,
) -> list[Citation]:
    chunk_count = (
        await session.execute(
            select(func.count())
            .select_from(Chunk)
            .where(Chunk.org_id == org_id, Chunk.workspace_id == workspace_id)
        )
    ).scalar_one()
    if not chunk_count:
        return []

    query_tokens = tokenize(query)
    embedding_result = await embedder.embed_texts([query], "query")
    query_vector = embedding_result.vectors[0] if embedding_result.vectors else []
    dialect = session.get_bind().dialect.name if session.get_bind() is not None else "sqlite"

    merged: dict[uuid.UUID, _Candidate] = {}

    def add_candidate(
        chunk: Chunk,
        title: str,
        uri: str | None,
        *,
        vector_rank: int | None = None,
        fts_rank: int | None = None,
        vector_score: float = 0.0,
        fts_score: float = 0.0,
    ) -> None:
        candidate = merged.get(chunk.id)
        if candidate is None:
            candidate = _Candidate(chunk=chunk, document_title=title, source_uri=uri)
            merged[chunk.id] = candidate
        if vector_rank is not None:
            candidate.vector_rank = vector_rank
            candidate.vector_score = vector_score
        if fts_rank is not None:
            candidate.fts_rank = fts_rank
            candidate.fts_score = fts_score

    base_filter = (Chunk.org_id == org_id, Chunk.workspace_id == workspace_id)

    # --- vector candidates -------------------------------------------------
    if dialect == "postgresql" and query_vector:
        rows = (
            await session.execute(
                select(Chunk, Document.title, Document.uri)
                .join(Document, Document.id == Chunk.document_id)
                .where(*base_filter, Chunk.embedding.is_not(None))
                .order_by(Chunk.embedding.cosine_distance(query_vector))  # type: ignore[attr-defined]
                .limit(candidates)
            )
        ).all()
        for rank, (chunk, title, uri) in enumerate(rows, start=1):
            add_candidate(chunk, title, uri, vector_rank=rank)
    elif query_vector:
        rows = (
            await session.execute(
                select(Chunk, Document.title, Document.uri)
                .join(Document, Document.id == Chunk.document_id)
                .where(*base_filter, Chunk.embedding.is_not(None))
            )
        ).all()
        scored = [
            (cosine_similarity(query_vector, list(chunk.embedding or [])), chunk, title, uri)
            for chunk, title, uri in rows
        ]
        scored.sort(key=lambda item: item[0], reverse=True)
        for rank, (score, chunk, title, uri) in enumerate(scored[:candidates], start=1):
            add_candidate(chunk, title, uri, vector_rank=rank, vector_score=score)

    # --- full-text candidates ---------------------------------------------
    if dialect == "postgresql":
        rank_expr = func.ts_rank(
            func.to_tsvector("english", Chunk.content),
            func.websearch_to_tsquery("english", query),
        )
        rows = (
            await session.execute(
                select(Chunk, Document.title, Document.uri, rank_expr.label("score"))
                .join(Document, Document.id == Chunk.document_id)
                .where(
                    *base_filter,
                    func.to_tsvector("english", Chunk.content).op("@@")(
                        func.websearch_to_tsquery("english", query)
                    ),
                )
                .order_by(rank_expr.desc())
                .limit(candidates)
            )
        ).all()
        for rank, (chunk, title, uri, score) in enumerate(rows, start=1):
            add_candidate(chunk, title, uri, fts_rank=rank, fts_score=float(score or 0.0))
    elif query_tokens:
        rows = (
            await session.execute(
                select(Chunk, Document.title, Document.uri)
                .join(Document, Document.id == Chunk.document_id)
                .where(*base_filter)
            )
        ).all()
        scored_fts = [
            (
                lexical_score(query_tokens, chunk.content, list(chunk.heading_path or []), title),
                chunk,
                title,
                uri,
            )
            for chunk, title, uri in rows
        ]
        scored_fts.sort(key=lambda item: item[0], reverse=True)
        for rank, (score, chunk, title, uri) in enumerate(scored_fts[:candidates], start=1):
            if score > 0:
                add_candidate(chunk, title, uri, fts_rank=rank, fts_score=score)

    if not merged:
        return []

    # --- reciprocal rank fusion -------------------------------------------
    fused: list[tuple[float, _Candidate]] = []
    for candidate in merged.values():
        score = 0.0
        if candidate.vector_rank is not None:
            score += 1.0 / (_RRF_K + candidate.vector_rank)
        if candidate.fts_rank is not None:
            score += 1.0 / (_RRF_K + candidate.fts_rank)
        candidate.meta_scores["rrf"] = score
        fused.append((score, candidate))
    fused.sort(key=lambda item: item[0], reverse=True)

    # --- rerank (BYOK provider when configured, lexical otherwise) ---------
    top_candidates = fused[: max(limit * 3, limit)]
    rerank_inputs = [
        RerankCandidate(
            text=candidate.chunk.content,
            title=candidate.document_title,
            heading_path=list(candidate.chunk.heading_path or []),
        )
        for _score, candidate in top_candidates
    ]
    active_reranker: Reranker = reranker or LexicalReranker()
    try:
        rerank_scores = await active_reranker.rerank_scores(query, rerank_inputs)
        if len(rerank_scores) != len(top_candidates):
            raise ValueError("reranker returned an unexpected score count")
    except Exception:  # noqa: BLE001 - reranking must never break retrieval
        logger.warning(
            "reranker %s failed; falling back to lexical scores", type(active_reranker).__name__
        )
        rerank_scores = await LexicalReranker().rerank_scores(query, rerank_inputs)

    reranked: list[tuple[float, _Candidate]] = []
    for (rrf_score, candidate), rerank_score in zip(top_candidates, rerank_scores, strict=True):
        final = rrf_score * 100.0 + rerank_score
        candidate.meta_scores["rerank"] = final
        reranked.append((final, candidate))
    reranked.sort(key=lambda item: item[0], reverse=True)

    results: list[Citation] = []
    for score, candidate in reranked[:limit]:
        chunk = candidate.chunk
        results.append(
            Citation(
                chunk_id=chunk.id,
                document_id=chunk.document_id,
                document_title=candidate.document_title,
                heading_path=list(chunk.heading_path or []),
                page=chunk.page,
                section=chunk.section,
                snippet=make_snippet(chunk.content, query_tokens),
                score=round(score, 4),
                source_uri=candidate.source_uri,
                vector_rank=candidate.vector_rank,
                fts_rank=candidate.fts_rank,
            )
        )
    return results


def citation_to_dict(citation: Citation) -> dict[str, object]:
    return {
        "chunk_id": str(citation.chunk_id),
        "document_id": str(citation.document_id),
        "document_title": citation.document_title,
        "heading_path": citation.heading_path,
        "page": citation.page,
        "section": citation.section,
        "snippet": citation.snippet,
        "score": citation.score,
        "source_uri": citation.source_uri,
        "vector_rank": citation.vector_rank,
        "fts_rank": citation.fts_rank,
    }
