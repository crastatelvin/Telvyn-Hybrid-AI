"""Graph RAG data models for Neo4j entities and relationships.

Graph RAG is for relationship questions (ownership, dependencies, multi-hop impact).
Document Q&A continues to use hybrid vector + FTS + rerank.

Schema:
  Entities: Project, Service, Team, Person, Incident, Policy, Environment, Document, Chunk
  Edges:    OWNS, DEPENDS_ON, PART_OF, MENTIONS, AFFECTS, SUPERSEDES, AUTHORED_BY

Every edge stores provenance (document_id, chunk_id, confidence, extractor, timestamp).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

# ---------------------------------------------------------------------------
# Backend selection
# ---------------------------------------------------------------------------

GraphBackend = Literal["neo4j", "age", "none"]

# ---------------------------------------------------------------------------
# Entity types
# ---------------------------------------------------------------------------

ENTITY_TYPES = (
    "Project",
    "Service",
    "Team",
    "Person",
    "Incident",
    "Policy",
    "Environment",
    "Document",
    "Chunk",
)

# ---------------------------------------------------------------------------
# Edge types
# ---------------------------------------------------------------------------

EDGE_TYPES = (
    "OWNS",
    "DEPENDS_ON",
    "PART_OF",
    "MENTIONS",
    "AFFECTS",
    "SUPERSEDES",
    "AUTHORED_BY",
)

# ---------------------------------------------------------------------------
# Confidence tiers
# ---------------------------------------------------------------------------

CONFIDENCE_HIGH = "high"
CONFIDENCE_MEDIUM = "medium"
CONFIDENCE_LOW = "low"

# Ordering used when merging/choosing the highest-confidence edge or entity.
confidence_rank = {
    CONFIDENCE_HIGH: 3,
    CONFIDENCE_MEDIUM: 2,
    CONFIDENCE_LOW: 1,
}

# ---------------------------------------------------------------------------
# Review status for low-confidence edges
# ---------------------------------------------------------------------------

REVIEW_PENDING = "pending"
REVIEW_APPROVED = "approved"
REVIEW_REJECTED = "rejected"


def _json_type() -> Any:
    """JSON type that works on both Postgres and SQLite."""
    return JSONB().as_variant(JSON) if _is_postgres() else JSON()


def _is_postgres() -> bool:
    """Check if we're running on Postgres (used for type resolution)."""
    return _DB_DIALECT == "postgresql"


_DBDialect: str = "sqlite"  # overridden by app.db at import time
try:
    from app.db import DB_DIALECT as _DB_DIALECT  # type: ignore[no-redef]
except Exception:  # pragma: no cover - fallback when imported standalone
    _DB_DIALECT = "sqlite"


# ---------------------------------------------------------------------------
# Entity
# ---------------------------------------------------------------------------


class GraphEntity(Base):
    """A node in the knowledge graph (Project, Service, Team, etc.)."""

    __tablename__ = "graph_entities"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orgs.id", ondelete="CASCADE"), index=True
    )
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(index=True)

    entity_type: Mapped[str] = mapped_column(String(64), index=True)
    canonical_key: Mapped[str] = mapped_column(String(256), index=True)
    name: Mapped[str] = mapped_column(String(256))

    # Aliases enable entity resolution (e.g. "svc-api" -> canonical "api-service")
    aliases: Mapped[list[str]] = mapped_column(_json_type(), default=list)

    # Rich attributes from extraction (manifest fields, repo metadata, etc.)
    attributes: Mapped[dict[str, Any]] = mapped_column(_json_type(), default=dict)

    # Provenance: which document introduced this entity
    first_source_document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), nullable=True
    )
    source_chunk_ids: Mapped[list[str]] = mapped_column(_json_type(), default=list)

    confidence: Mapped[str] = mapped_column(String(16), default=CONFIDENCE_MEDIUM)
    confidence_score: Mapped[float] = mapped_column(default=0.5)

    review_status: Mapped[str] = mapped_column(String(16), default=REVIEW_PENDING, index=True)
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("graph_entities.id", ondelete="SET NULL"), nullable=True
    )

    # Document version this entity was extracted from (for incremental updates)
    source_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("document_versions.id", ondelete="SET NULL"), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow
    )

    __table_args__ = (
        UniqueConstraint(
            "org_id", "entity_type", "canonical_key", name="uq_graph_entity_canonical"
        ),
        Index("ix_graph_entities_type_key", "org_id", "entity_type", "canonical_key"),
    )


# ---------------------------------------------------------------------------
# Edge (relationship)
# ---------------------------------------------------------------------------


class GraphEdge(Base):
    """A directed relationship between two graph entities."""

    __tablename__ = "graph_edges"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orgs.id", ondelete="CASCADE"), index=True
    )

    source_entity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("graph_entities.id", ondelete="CASCADE"), index=True
    )
    target_entity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("graph_entities.id", ondelete="CASCADE"), index=True
    )

    edge_type: Mapped[str] = mapped_column(String(64), index=True)

    # Provenance
    source_document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), nullable=True
    )
    source_chunk_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("chunks.id", ondelete="SET NULL"), nullable=True
    )
    source_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("document_versions.id", ondelete="SET NULL"), nullable=True
    )

    extractor: Mapped[str] = mapped_column(String(128), default="heuristic")
    confidence: Mapped[str] = mapped_column(String(16), default=CONFIDENCE_MEDIUM)
    confidence_score: Mapped[float] = mapped_column(default=0.5)

    attributes: Mapped[dict[str, Any]] = mapped_column(_json_type(), default=dict)

    # Avoid duplicate edges between the same pair of entities with the same type
    dedupe_key: Mapped[str] = mapped_column(String(512), index=True)

    review_status: Mapped[str] = mapped_column(String(16), default=REVIEW_PENDING, index=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow
    )

    __table_args__ = (
        UniqueConstraint(
            "org_id",
            "source_entity_id",
            "target_entity_id",
            "edge_type",
            name="uq_graph_edge",
        ),
        Index("ix_graph_edges_source", "source_entity_id", "edge_type"),
        Index("ix_graph_edges_target", "target_entity_id", "edge_type"),
    )


# ---------------------------------------------------------------------------
# Document extraction run (for auditing / review queue)
# ---------------------------------------------------------------------------


class GraphExtractionRun(Base):
    """Tracks a single extraction pass over a document version."""

    __tablename__ = "graph_extraction_runs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orgs.id", ondelete="CASCADE"), index=True
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    document_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("document_versions.id", ondelete="SET NULL"), nullable=True
    )

    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending/running/done/failed
    backend: Mapped[str] = mapped_column(String(32), default="neo4j")

    entities_created: Mapped[int] = mapped_column(default=0)
    edges_created: Mapped[int] = mapped_column(default=0)
    edges_needing_review: Mapped[int] = mapped_column(default=0)

    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
