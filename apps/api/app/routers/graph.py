"""Graph RAG API routes.

Endpoints:
  POST   /api/v1/graph/extract       -> run extraction on a document version
  GET    /api/v1/graph/entities      -> search entities
  GET    /api/v1/graph/entities/{id} -> fetch one entity
  GET    /api/v1/graph/neighborhood  -> fetch a neighborhood
  GET    /api/v1/graph/path          -> find a path between entities
  GET    /api/v1/graph/stats         -> admin health stats
  GET    /api/v1/graph/extract/runs  -> list extraction runs
  PATCH  /api/v1/graph/edges/{id}    -> review/decide a low-confidence edge
  PATCH  /api/v1/graph/entities/{id} -> review/decide a low-confidence entity
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.deps import ContextDep, SessionDep
from app.services.graph.extraction import ExtractionSummary, run_extraction
from app.services.graph.models import (
    REVIEW_APPROVED,
    REVIEW_REJECTED,
    GraphEdge,
    GraphEntity,
    GraphExtractionRun,
)
from app.services.graph.store import (
    GraphStats,
    GraphStore,
    get_graph_store_safe,
)

router = APIRouter(prefix="/graph", tags=["graph"])

# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class ExtractRequest(BaseModel):
    document_id: uuid.UUID
    text: str | None = Field(default=None, description="Document text; defaults to stored content")
    document_name: str = Field(default="document", max_length=256)
    version_id: uuid.UUID | None = None
    source_chunk_id: uuid.UUID | None = None
    provider: str | None = None
    model: str | None = None
    use_structured_only: bool = False


class ExtractResponse(BaseModel):
    run_id: str
    document_id: str
    entities_created: int
    edges_created: int
    edges_needing_review: int
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None


class EntitySearchResponse(BaseModel):
    query: str
    entities: list[dict[str, Any]]
    total: int


class EntityDetailResponse(BaseModel):
    entity: dict[str, Any]
    edges_out: list[dict[str, Any]]
    edges_in: list[dict[str, Any]]


class NeighborhoodResponse(BaseModel):
    seeds: list[dict[str, Any]]
    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]]
    paths: list[dict[str, Any]]
    truncated: bool
    context_text: str = ""


class PathResponse(BaseModel):
    found: bool
    path: dict[str, Any] | None = None
    source_entity_id: str
    target_entity_id: str


class StatsResponse(BaseModel):
    stats: GraphStats
    backend: str


class ExtractionRunResponse(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    document_version_id: uuid.UUID | None
    status: str
    backend: str
    entities_created: int
    edges_created: int
    edges_needing_review: int
    error: str | None
    created_at: datetime
    completed_at: datetime | None


class DecideRequest(BaseModel):
    decision: str = Field(..., description="approved or rejected")
    reason: str | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _get_store(org_id: str) -> GraphStore:
    store = await get_graph_store_safe(org_id)
    if store.name == "none":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Graph RAG is disabled (TELVYN_GRAPH_BACKEND=none).",
        )
    return store


async def _require_role_admin(context) -> None:
    """Check the caller has owner/admin role in the context's org."""
    if context.role not in ("owner", "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required.",
        )


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------


@router.post("/extract", response_model=ExtractResponse, status_code=status.HTTP_201_CREATED)
async def extract_document(
    payload: ExtractRequest,
    context: ContextDep,
    db: SessionDep,
):
    """Run entity/edge extraction for a document version."""
    org_id = str(context.org.id)

    # Verify the document belongs to this org.
    from app.models import Document

    doc_stmt = select(Document).where(
        Document.id == payload.document_id,
        Document.org_id == context.org.id,
    )
    document = (await db.execute(doc_stmt)).scalar_one_or_none()
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")

    summary: ExtractionSummary = await run_extraction(
        str(payload.document_id),
        org_id=org_id,
        text=payload.text,
        document_name=payload.document_name,
        version_id=str(payload.version_id) if payload.version_id else None,
        source_chunk_id=str(payload.source_chunk_id) if payload.source_chunk_id else None,
        provider=payload.provider,
        model=payload.model,
        use_structured_only=payload.use_structured_only,
    )

    return ExtractResponse(
        run_id=summary.run_id,
        document_id=summary.document_id,
        entities_created=summary.entities_created,
        edges_created=summary.edges_created,
        edges_needing_review=summary.edges_needing_review,
        warnings=summary.warnings,
        error=summary.error,
    )


# ---------------------------------------------------------------------------
# Entity search / detail
# ---------------------------------------------------------------------------


@router.get("/entities", response_model=EntitySearchResponse)
async def search_entities(
    context: ContextDep,
    q: str = Query(..., min_length=1, max_length=200),
    entity_type: str | None = Query(None, description="Filter by entity type"),
    limit: int = Query(25, ge=1, le=100),
):
    """Search graph entities by name, canonical key, or alias."""
    store = await _get_store(str(context.org.id))

    entity_types = [entity_type] if entity_type else None
    entities = await store.search_entities(
        str(context.org.id),
        q,
        entity_types=entity_types,
        limit=limit,
    )
    return EntitySearchResponse(query=q, entities=entities, total=len(entities))


@router.get("/entities/{entity_id}", response_model=EntityDetailResponse)
async def get_entity(
    entity_id: uuid.UUID,
    context: ContextDep,
):
    """Fetch an entity with its outgoing and incoming edges."""
    store = await _get_store(str(context.org.id))
    org_id = str(context.org.id)

    entity = await store.get_entity(org_id, str(entity_id))
    if entity is None:
        raise HTTPException(status_code=404, detail="Entity not found.")

    # Fetch edges using the neighborhood (depth 1) and filter around the entity.
    neighborhood = await store.get_neighborhood(
        org_id,
        [str(entity_id)],
        max_depth=1,
        max_nodes=500,
    )
    edges_out = [
        e
        for e in neighborhood.edges
        if e.get("source_entity_id") == str(entity_id)
    ]
    edges_in = [
        e
        for e in neighborhood.edges
        if e.get("target_entity_id") == str(entity_id)
    ]

    return EntityDetailResponse(
        entity=entity,
        edges_out=edges_out,
        edges_in=edges_in,
    )


# ---------------------------------------------------------------------------
# Neighborhood / path
# ---------------------------------------------------------------------------


@router.get("/neighborhood", response_model=NeighborhoodResponse)
async def get_neighborhood(
    context: ContextDep,
    seed_ids: str = Query(..., description="Comma-separated entity IDs"),
    max_depth: int = Query(2, ge=1, le=4),
    edge_types: str | None = Query(None, description="Comma-separated edge types"),
    max_nodes: int = Query(200, ge=1, le=500),
):
    """Fetch the neighborhood around one or more seed entities."""
    store = await _get_store(str(context.org.id))
    org_id = str(context.org.id)

    seeds = [s.strip() for s in seed_ids.split(",") if s.strip()]
    if not seeds:
        raise HTTPException(status_code=400, detail="At least one seed entity ID is required.")

    edge_type_list = (
        [t.strip() for t in edge_types.split(",") if t.strip()] if edge_types else None
    )

    neighborhood = await store.get_neighborhood(
        org_id,
        seeds,
        max_depth=max_depth,
        edge_types=edge_type_list,
        max_nodes=max_nodes,
    )

    # Assemble a short context string for the UI.
    context_text = "Graph context:"
    for node in neighborhood.nodes[:40]:
        context_text += f"\n- {node.get('entity_type')}: {node.get('name')}"
    for edge in neighborhood.edges[:60]:
        context_text += (
            f"\n- {edge.get('source_entity_id')} --{edge.get('edge_type')}--> "
            f"{edge.get('target_entity_id')}"
        )

    return NeighborhoodResponse(
        seeds=neighborhood.seeds,
        nodes=neighborhood.nodes,
        edges=neighborhood.edges,
        paths=neighborhood.paths,
        truncated=neighborhood.truncated,
        context_text=context_text,
    )


@router.get("/path", response_model=PathResponse)
async def get_path(
    context: ContextDep,
    source_entity_id: str = Query(...),
    target_entity_id: str = Query(...),
    max_depth: int = Query(4, ge=1, le=8),
    edge_types: str | None = Query(None, description="Comma-separated edge types"),
):
    """Find a shortest path between two entities."""
    store = await _get_store(str(context.org.id))
    org_id = str(context.org.id)

    edge_type_list = (
        [t.strip() for t in edge_types.split(",") if t.strip()] if edge_types else None
    )

    path = await store.find_path(
        org_id,
        source_entity_id,
        target_entity_id,
        max_depth=max_depth,
        edge_types=edge_type_list,
    )

    if path is None:
        return PathResponse(
            found=False,
            source_entity_id=source_entity_id,
            target_entity_id=target_entity_id,
        )

    return PathResponse(
        found=True,
        path={
            "source_entity_id": path.source_entity_id,
            "target_entity_id": path.target_entity_id,
            "length": path.length,
            "hops": path.hops,
        },
        source_entity_id=source_entity_id,
        target_entity_id=target_entity_id,
    )


# ---------------------------------------------------------------------------
# Stats / extraction runs / review
# ---------------------------------------------------------------------------


@router.get("/stats", response_model=StatsResponse)
async def get_stats(context: ContextDep):
    """Return graph counts and health metrics (admin)."""
    await _require_role_admin(context)
    store = await _get_store(str(context.org.id))
    stats = await store.stats(str(context.org.id))
    return StatsResponse(stats=stats, backend=store.name)


@router.get("/extract/runs", response_model=list[ExtractionRunResponse])
async def list_extraction_runs(
    context: ContextDep,
    db: SessionDep,
    document_id: uuid.UUID | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
):
    """List graph extraction runs (newest first)."""
    stmt = (
        select(GraphExtractionRun)
        .where(GraphExtractionRun.org_id == context.org.id)
        .order_by(GraphExtractionRun.created_at.desc())
        .limit(limit)
    )
    if document_id:
        stmt = stmt.where(GraphExtractionRun.document_id == document_id)

    runs = list((await db.execute(stmt)).scalars().all())
    return [
        ExtractionRunResponse(
            id=run.id,
            document_id=run.document_id,
            document_version_id=run.document_version_id,
            status=run.status,
            backend=run.backend,
            entities_created=run.entities_created,
            edges_created=run.edges_created,
            edges_needing_review=run.edges_needing_review,
            error=run.error,
            created_at=run.created_at,
            completed_at=run.completed_at,
        )
        for run in runs
    ]


@router.patch("/edges/{edge_id}", response_model=dict[str, Any])
async def decide_edge(
    edge_id: uuid.UUID,
    payload: DecideRequest,
    context: ContextDep,
    db: SessionDep,
):
    """Review and decide a low-confidence edge (admin only)."""
    await _require_role_admin(context)
    stmt = select(GraphEdge).where(
        GraphEdge.id == edge_id,
        GraphEdge.org_id == context.org.id,
    )
    edge = (await db.execute(stmt)).scalar_one_or_none()
    if edge is None:
        raise HTTPException(status_code=404, detail="Edge not found.")

    edge.review_status = REVIEW_APPROVED if payload.decision == "approved" else REVIEW_REJECTED
    edge.attributes = dict(edge.attributes or {})
    edge.attributes["review_reason"] = payload.reason
    edge.attributes["reviewed_by"] = str(context.user.id)
    edge.attributes["reviewed_at"] = datetime.utcnow().isoformat()

    await db.commit()
    await db.refresh(edge)
    return {
        "id": str(edge.id),
        "review_status": edge.review_status,
        "attributes": edge.attributes,
    }


@router.patch("/entities/{entity_id}", response_model=dict[str, Any])
async def decide_entity(
    entity_id: uuid.UUID,
    payload: DecideRequest,
    context: ContextDep,
    db: SessionDep,
):
    """Review and decide a low-confidence entity (admin only)."""
    await _require_role_admin(context)
    stmt = select(GraphEntity).where(
        GraphEntity.id == entity_id,
        GraphEntity.org_id == context.org.id,
    )
    entity = (await db.execute(stmt)).scalar_one_or_none()
    if entity is None:
        raise HTTPException(status_code=404, detail="Entity not found.")

    entity.review_status = REVIEW_APPROVED if payload.decision == "approved" else REVIEW_REJECTED
    entity.attributes = dict(entity.attributes or {})
    entity.attributes["review_reason"] = payload.reason
    entity.attributes["reviewed_by"] = str(context.user.id)
    entity.attributes["reviewed_at"] = datetime.utcnow().isoformat()

    await db.commit()
    await db.refresh(entity)
    return {
        "id": str(entity.id),
        "review_status": entity.review_status,
        "attributes": entity.attributes,
    }
