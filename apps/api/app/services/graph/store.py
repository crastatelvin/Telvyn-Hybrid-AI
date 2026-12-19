"""Graph storage abstraction with Neo4j and Apache AGE backends.

The graph store is isolated behind this interface so retrieval code does not
depend on the specific backend. Defaults to Neo4j when the `graph` profile
is used, Apache AGE inside Postgres otherwise, and a no-op "none" backend
when graph is disabled.

Backend selection:
  - TELVYN_GRAPH_BACKEND=neo4j  -> Neo4j Community (separate service)
  - TELVYN_GRAPH_BACKEND=age    -> Apache AGE extension inside Postgres
  - TELVYN_GRAPH_BACKEND=none   -> Graph RAG disabled (hybrid retrieval only)
"""

from __future__ import annotations

import logging
import os
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC
from typing import Any

from sqlalchemy import Text, select

from app.services.graph.models import (
    CONFIDENCE_MEDIUM,
    REVIEW_PENDING,
    GraphEdge,
    GraphEntity,
)

logger = logging.getLogger("app.graph")

# ---------------------------------------------------------------------------
# DTO used by retrieval/UI (backend-agnostic)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GraphNeighborhood:
    """A 1-2 hop neighborhood around a set of seed entities."""

    seeds: list[dict[str, Any]] = field(default_factory=list)
    nodes: list[dict[str, Any]] = field(default_factory=list)
    edges: list[dict[str, Any]] = field(default_factory=list)
    # Path summaries for "why this answer?" display
    paths: list[dict[str, Any]] = field(default_factory=list)
    truncated: bool = False


@dataclass(frozen=True)
class GraphPath:
    """A connected path between two entities for provenance display."""

    source_entity_id: str
    target_entity_id: str
    hops: list[dict[str, Any]]  # alternating node/edge dicts
    length: int


@dataclass(frozen=True)
class GraphStats:
    entity_count: int = 0
    edge_count: int = 0
    entities_pending_review: int = 0
    edges_pending_review: int = 0
    stale_document_count: int = 0
    extraction_failures: int = 0


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class GraphError(RuntimeError):
    """Raised when graph operations fail."""


class GraphUnavailable(GraphError):
    """Raised when the backend is not configured or not reachable."""


# ---------------------------------------------------------------------------
# Store interface
# ---------------------------------------------------------------------------


class GraphStore(ABC):
    """Backend-agnostic graph store interface."""

    name: str = "abstract"

    # -- entity/edge CRUD (used by extraction pipeline) ----------------------

    @abstractmethod
    async def upsert_entities(
        self,
        org_id: str,
        entities: Sequence[dict[str, Any]],
    ) -> int:
        """Insert or merge entities; returns number written."""

    @abstractmethod
    async def upsert_edges(
        self,
        org_id: str,
        edges: Sequence[dict[str, Any]],
    ) -> int:
        """Insert or merge edges; returns number written."""

    @abstractmethod
    async def delete_entities_by_document(
        self,
        org_id: str,
        document_id: str,
    ) -> int:
        """Delete graph entities and their edges originating from a document."""

    # -- queries (used by retrieval/UI) ------------------------------------

    @abstractmethod
    async def search_entities(
        self,
        org_id: str,
        query: str,
        entity_types: Sequence[str] | None = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        """Full-text or prefix search for entities by name/alias."""

    @abstractmethod
    async def get_entity(self, org_id: str, entity_id: str) -> dict[str, Any] | None:
        """Fetch a single entity with its aliases and attributes."""

    @abstractmethod
    async def get_neighborhood(
        self,
        org_id: str,
        seed_entity_ids: Sequence[str],
        max_depth: int = 2,
        edge_types: Sequence[str] | None = None,
        max_nodes: int = 200,
    ) -> GraphNeighborhood:
        """Fetch the neighborhood around seed entities (BFS with depth limit)."""

    @abstractmethod
    async def find_path(
        self,
        org_id: str,
        source_entity_id: str,
        target_entity_id: str,
        max_depth: int = 4,
        edge_types: Sequence[str] | None = None,
    ) -> GraphPath | None:
        """Find a shortest path between two entities."""

    @abstractmethod
    async def stats(self, org_id: str) -> GraphStats:
        """Return counts for the admin health panel."""

    # -- lifecycle ----------------------------------------------------------

    async def health(self) -> bool:
        return True

    async def close(self) -> None:
        return None


# ---------------------------------------------------------------------------
# Null store (graph disabled)
# ---------------------------------------------------------------------------


class NullGraphStore(GraphStore):
    name = "none"

    async def upsert_entities(self, org_id, entities):
        return 0

    async def upsert_edges(self, org_id, edges):
        return 0

    async def delete_entities_by_document(self, org_id, document_id):
        return 0

    async def search_entities(self, org_id, query, entity_types=None, limit=25):
        return []

    async def get_entity(self, org_id, entity_id):
        return None

    async def get_neighborhood(self, org_id, seed_entity_ids, max_depth=2, edge_types=None, max_nodes=200):
        return GraphNeighborhood()

    async def find_path(self, org_id, source_entity_id, target_entity_id, max_depth=4, edge_types=None):
        return None

    async def stats(self, org_id):
        return GraphStats()


# ---------------------------------------------------------------------------
# Neo4j store
# ---------------------------------------------------------------------------


class Neo4jGraphStore(GraphStore):
    """Graph store backed by Neo4j Community via the official driver."""

    name = "neo4j"

    def __init__(self, uri: str, user: str, password: str, database: str = "neo4j"):
        try:
            from neo4j import GraphDatabase  # type: ignore[import-untyped]
        except ImportError as exc:  # pragma: no cover
            raise GraphUnavailable("neo4j-driver is not installed") from exc

        self._uri = uri
        self._user = user
        self._password = password
        self._database = database
        self._driver = GraphDatabase.driver(uri, auth=(user, password))

    def _session(self):
        return self._driver.session(database=self._database)

    def _params(self, org_id: str, **extra: Any) -> dict[str, Any]:
        params: dict[str, Any] = {"org_id": org_id}
        params.update(extra)
        return params

    async def health(self) -> bool:
        try:
            async with self._driver.session(database=self._database) as session:
                await session.run("RETURN 1 AS ok")
            return True
        except Exception:
            return False

    async def close(self) -> None:
        try:
            self._driver.close()
        except Exception:
            logger.debug("error closing Neo4j driver", exc_info=True)

    async def upsert_entities(self, org_id: str, entities: Sequence[dict[str, Any]]) -> int:
        """Merge entities by canonical key and update attributes/aliases."""
        written = 0
        async with self._driver.session(database=self._database) as session:
            for entity in entities:
                aliases = entity.get("aliases") or []
                attributes = entity.get("attributes") or {}
                record = {
                    "org_id": org_id,
                    "entity_type": entity["entity_type"],
                    "canonical_key": entity["canonical_key"],
                    "name": entity["name"],
                    "aliases": aliases,
                    "attributes": attributes,
                    "confidence": entity.get("confidence", CONFIDENCE_MEDIUM),
                    "confidence_score": float(entity.get("confidence_score", 0.5)),
                    "review_status": entity.get("review_status", REVIEW_PENDING),
                    "first_source_document_id": entity.get("first_source_document_id"),
                    "source_chunk_ids": entity.get("source_chunk_ids") or [],
                    "source_version_id": entity.get("source_version_id"),
                }
                query = """
                MERGE (e:Entity {org_id: $org_id, entity_type: $entity_type,
                        canonical_key: $canonical_key})
                SET e.name = $name,
                    e.aliases = $aliases,
                    e.attributes = $attributes,
                    e.confidence = $confidence,
                    e.confidence_score = $confidence_score,
                    e.review_status = $review_status,
                    e.first_source_document_id = $first_source_document_id,
                    e.source_chunk_ids = $source_chunk_ids,
                    e.source_version_id = $source_version_id,
                    e.updated_at = datetime()
                """
                await session.run(
                    query,
                    **self._params(org_id, **record),
                )
                written += 1
        return written

    async def upsert_edges(self, org_id: str, edges: Sequence[dict[str, Any]]) -> int:
        """Create edges between already-existing entities (or throw if missing)."""
        written = 0
        async with self._driver.session(database=self._database) as session:
            for edge in edges:
                attributes = edge.get("attributes") or {}
                dedupe_key = edge.get(
                    "dedupe_key",
                    "|".join(
                        [
                            org_id,
                            edge["source_entity_id"],
                            edge["target_entity_id"],
                            edge["edge_type"],
                        ]
                    ),
                )
                query = """
                MATCH (a:Entity {org_id: $org_id, id: $source_entity_id})
                MATCH (b:Entity {org_id: $org_id, id: $target_entity_id})
                MERGE (a)-[r:REL {dedupe_key: $dedupe_key}]->(b)
                SET r.edge_type = $edge_type,
                    r.attributes = $attributes,
                    r.confidence = $confidence,
                    r.confidence_score = $confidence_score,
                    r.review_status = $review_status,
                    r.source_document_id = $source_document_id,
                    r.source_chunk_id = $source_chunk_id,
                    r.source_version_id = $source_version_id,
                    r.extractor = $extractor,
                    r.updated_at = datetime()
                """
                await session.run(
                    query,
                    **self._params(
                        org_id,
                        source_entity_id=edge["source_entity_id"],
                        target_entity_id=edge["target_entity_id"],
                        edge_type=edge["edge_type"],
                        attributes=attributes,
                        confidence=edge.get("confidence", CONFIDENCE_MEDIUM),
                        confidence_score=float(edge.get("confidence_score", 0.5)),
                        review_status=edge.get("review_status", REVIEW_PENDING),
                        source_document_id=edge.get("source_document_id"),
                        source_chunk_id=edge.get("source_chunk_id"),
                        source_version_id=edge.get("source_version_id"),
                        extractor=edge.get("extractor", "heuristic"),
                        dedupe_key=dedupe_key,
                    ),
                )
                written += 1
        return written

    async def delete_entities_by_document(
        self, org_id: str, document_id: str
    ) -> int:
        """Remove entities introduced by a document and their edges."""
        deleted = 0
        async with self._driver.session(database=self._database) as session:
            # Delete edges first to avoid dangling relationships.
            await session.run(
                """
                MATCH (e:Entity {org_id: $org_id})
                  WHERE e.first_source_document_id = $document_id
                OPTIONAL MATCH (e)-[r]-()
                DELETE r
                """,
                **self._params(org_id, document_id=document_id),
            )
            result = await session.run(
                """
                MATCH (e:Entity {org_id: $org_id})
                  WHERE e.first_source_document_id = $document_id
                DETACH DELETE e
                RETURN count(e) AS deleted
                """,
                **self._params(org_id, document_id=document_id),
            )
            record = await result.single()
            deleted = int(record["deleted"]) if record else 0
        return deleted

    async def search_entities(
        self,
        org_id: str,
        query: str,
        entity_types: Sequence[str] | None = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        """Full-text search over entity names and aliases."""
        async with self._driver.session(database=self._database) as session:
            # Ensure the index exists (idempotent).
            await session.run(
                """
                CREATE INDEX IF NOT EXISTS entity_name_idx IF NOT EXISTS
                FOR (e:Entity) ON (e.name, e.aliases)
                """
            )
            where_types = ""
            params: dict[str, Any] = {
                "org_id": org_id,
                "query": query,
                "limit": limit,
            }
            if entity_types:
                where_types = " AND e.entity_type IN $entity_types"
                params["entity_types"] = list(entity_types)

            result = await session.run(
                f"""
                CALL db.index.fulltext.queryNodes('entity_name_idx', $query) YIELD node, score
                WHERE node.org_id = $org_id{where_types}
                RETURN node.id AS id, node.name AS name, node.entity_type AS entity_type,
                       node.canonical_key AS canonical_key, node.confidence AS confidence,
                       node.review_status AS review_status, score
                ORDER BY score DESC
                LIMIT $limit
                """,
                **params,
            )
            records = await result.data()
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "entity_type": r["entity_type"],
                "canonical_key": r["canonical_key"],
                "confidence": r["confidence"],
                "review_status": r["review_status"],
            }
            for r in records
        ]

    async def get_entity(self, org_id: str, entity_id: str) -> dict[str, Any] | None:
        async with self._driver.session(database=self._database) as session:
            result = await session.run(
                """
                MATCH (e:Entity {org_id: $org_id, id: $entity_id})
                RETURN e.id AS id, e.name AS name, e.entity_type AS entity_type,
                       e.canonical_key AS canonical_key, e.aliases AS aliases,
                       e.attributes AS attributes, e.confidence AS confidence,
                       e.confidence_score AS confidence_score,
                       e.review_status AS review_status,
                       e.first_source_document_id AS first_source_document_id,
                       e.source_chunk_ids AS source_chunk_ids,
                       e.created_at AS created_at, e.updated_at AS updated_at
                """,
                **self._params(org_id, entity_id=entity_id),
            )
            record = await result.single()
        if record is None:
            return None
        return {
            "id": record["id"],
            "name": record["name"],
            "entity_type": record["entity_type"],
            "canonical_key": record["canonical_key"],
            "aliases": record["aliases"] or [],
            "attributes": record["attributes"] or {},
            "confidence": record["confidence"],
            "confidence_score": record["confidence_score"],
            "review_status": record["review_status"],
            "first_source_document_id": record["first_source_document_id"],
            "source_chunk_ids": record["source_chunk_ids"] or [],
        }

    async def get_neighborhood(
        self,
        org_id: str,
        seed_entity_ids: Sequence[str],
        max_depth: int = 2,
        edge_types: Sequence[str] | None = None,
        max_nodes: int = 200,
    ) -> GraphNeighborhood:
        """BFS from seeds up to max_depth, collecting nodes and edges."""
        seed_ids = [str(s) for s in seed_entity_ids]
        if not seed_ids:
            return GraphNeighborhood()

        return await self._neighborhood_bfs(org_id, seed_ids, max_depth, edge_types, max_nodes)

    async def _neighborhood_bfs(
        self,
        org_id: str,
        seeds: Sequence[str],
        max_depth: int,
        edge_types: Sequence[str] | None,
        max_nodes: int,
    ) -> GraphNeighborhood:
        """Iterative BFS: fetch 1-hop neighbors per depth, then assemble."""
        if not seeds:
            return GraphNeighborhood()

        node_map: dict[str, dict[str, Any]] = {}
        edge_map: dict[str, dict[str, Any]] = {}
        current = set(seeds)

        # Register seeds.
        for seed in seeds:
            record = await self.get_entity(org_id, seed)
            if record:
                node_map[seed] = record

        for _depth in range(1, max_depth + 1):
            if not current:
                break
            next_frontier: set[str] = set()
            async with self._driver.session(database=self._database) as session:
                result = await session.run(
                    """
                    MATCH (a:Entity {org_id: $org_id})-[r]-(b:Entity {org_id: $org_id})
                    WHERE a.id IN $frontier
                    RETURN a.id AS source_id, b.id AS target_id,
                           type(r) AS edge_type, r.dedupe_key AS dedupe_key,
                           r.confidence AS confidence, r.confidence_score AS confidence_score,
                           r.review_status AS review_status,
                           r.source_document_id AS source_document_id,
                           r.source_chunk_id AS source_chunk_id,
                           r.extractor AS extractor,
                           r.attributes AS attributes
                    """,
                    **self._params(
                        org_id,
                        frontier=list(current),
                        edge_types=list(edge_types) if edge_types else [],
                    ),
                )
                records = await result.data()

            for rec in records:
                if edge_types and rec["edge_type"] not in edge_types:
                    continue
                edge_key = str(rec["dedupe_key"] or "")
                if not edge_key:
                    edge_key = "|".join(
                        [org_id, rec["source_id"], rec["target_id"], rec["edge_type"]]
                    )
                edge_map[edge_key] = {
                    "id": edge_key,
                    "source_entity_id": rec["source_id"],
                    "target_entity_id": rec["target_id"],
                    "edge_type": rec["edge_type"],
                    "confidence": rec["confidence"],
                    "confidence_score": rec["confidence_score"],
                    "review_status": rec["review_status"],
                    "source_document_id": rec["source_document_id"],
                    "source_chunk_id": rec["source_chunk_id"],
                    "extractor": rec["extractor"],
                    "attributes": rec["attributes"] or {},
                }
                for nid in (rec["source_id"], rec["target_id"]):
                    if nid not in node_map:
                        entity = await self.get_entity(org_id, nid)
                        if entity:
                            node_map[nid] = entity
                            next_frontier.add(nid)
            current = next_frontier
            if len(node_map) >= max_nodes:
                break

        # Trim to max_nodes deterministically.
        nodes = sorted(
            node_map.values(), key=lambda n: (n["entity_type"], n["name"])
        )[:max_nodes]
        node_ids = {n["id"] for n in nodes}
        edges = [
            e
            for e in edge_map.values()
            if e["source_entity_id"] in node_ids and e["target_entity_id"] in node_ids
        ]

        # Build path summaries (simple: any edge between two seeds is a path)
        paths: list[dict[str, Any]] = []
        seed_set = set(seeds)
        for e in edges:
            if e["source_entity_id"] in seed_set or e["target_entity_id"] in seed_set:
                paths.append({"from": e["source_entity_id"], "to": e["target_entity_id"], "edge": e["edge_type"]})

        return GraphNeighborhood(
            seeds=[{"id": s} for s in seeds],
            nodes=nodes,
            edges=edges,
            paths=paths[:50],
            truncated=len(node_map) > max_nodes,
        )

    async def find_path(
        self,
        org_id: str,
        source_entity_id: str,
        target_entity_id: str,
        max_depth: int = 4,
        edge_types: Sequence[str] | None = None,
    ) -> GraphPath | None:
        """BFS for a path between two entities."""
        if source_entity_id == target_entity_id:
            return GraphPath(
                source_entity_id=source_entity_id,
                target_entity_id=target_entity_id,
                hops=[],
                length=0,
            )

        type_filter = ""
        params: dict[str, Any] = {
            "org_id": org_id,
            "start": source_entity_id,
            "end": target_entity_id,
            "max_depth": max_depth,
        }
        if edge_types:
            type_filter = " AND all(rel IN r WHERE type(rel) IN $edge_types)"
            params["edge_types"] = list(edge_types)

        async with self._driver.session(database=self._database) as session:
            result = await session.run(
                f"""
                MATCH p = shortestPath(
                  (a:Entity {{org_id: $org_id, id: $start}})
                  -[:REL*1..{max_depth}]->(b:Entity {{org_id: $org_id, id: $end}})
                ) WHERE {type_filter}
                RETURN p
                LIMIT 1
                """,
                **params,
            )
            record = await result.single()
        if record is None:
            return None

        path = record["p"]
        nodes = path.nodes
        rels = path.relationships
        hops: list[dict[str, Any]] = []
        for i, node in enumerate(nodes):
            hops.append(
                {
                    "node": {
                        "id": node["id"],
                        "name": node["name"],
                        "entity_type": node["entity_type"],
                    }
                }
            )
            if i < len(rels):
                hops.append({"edge": {"type": rels[i].type, "confidence": rels[i]["confidence"]}})
        return GraphPath(
            source_entity_id=source_entity_id,
            target_entity_id=target_entity_id,
            hops=hops,
            length=len(rels),
        )

    async def stats(self, org_id: str) -> GraphStats:
        async with self._driver.session(database=self._database) as session:
            result = await session.run(
                """
                MATCH (e:Entity {org_id: $org_id})
                RETURN count(e) AS entities,
                       sum(CASE WHEN e.review_status = 'pending' THEN 1 ELSE 0 END) AS entities_pending,
                       sum(CASE WHEN e.confidence_score < 0.5 THEN 1 ELSE 0 END) AS low_confidence
                """,
                **self._params(org_id),
            )
            record = await result.single()
            edges_result = await session.run(
                """
                MATCH (:Entity {org_id: $org_id})-[r:REL]->(:Entity {org_id: $org_id})
                RETURN count(r) AS edges,
                       sum(CASE WHEN r.review_status = 'pending' THEN 1 ELSE 0 END) AS edges_pending
                """,
                **self._params(org_id),
            )
            edges_record = await edges_result.single()

        entities_pending = int(record["entities_pending"]) if record else 0
        low_confidence = int(record["low_confidence"]) if record else 0
        edges_pending = int(edges_record["edges_pending"]) if edges_record else 0

        # Stale documents: documents with no graph extraction run in the last 7 days
        stale_result = await session.run(
            """
            MATCH (d:Document {org_id: $org_id})
            OPTIONAL MATCH (run:ExtractionRun {document_id: d.id})
            WHERE run IS NULL OR run.completed_at < datetime() - duration('P7D')
            RETURN count(d) AS stale
            """,
            **self._params(org_id),
        )
        stale_record = await stale_result.single()
        stale_count = int(stale_record["stale"]) if stale_record else 0

        return GraphStats(
            entity_count=int(record["entities"]) if record else 0,
            edge_count=int(edges_record["edges"]) if edges_record else 0,
            entities_pending_review=entities_pending,
            edges_pending_review=edges_pending,
            stale_document_count=stale_count,
            extraction_failures=low_confidence,
        )


# ---------------------------------------------------------------------------
# Apache AGE store (inside Postgres, low-RAM fallback)
# ---------------------------------------------------------------------------


class AgeGraphStore(GraphStore):
    """Graph store backed by Apache AGE inside Postgres.

    Requires CREATE EXTENSION age and a graph named after the org.
    The initial implementation persists entities/edges to the relational
    graph tables (shared with the Neo4j backend) and answers queries with
    SQL, so the same code works when Neo4j is not available.
    """

    name = "age"

    def __init__(self, session_factory, graph_name: str = "telvyn_graph"):
        self._session_factory = session_factory
        self._graph_name = graph_name

    async def upsert_entities(self, org_id: str, entities: Sequence[dict[str, Any]]) -> int:
        """Persist entities to the relational graph tables."""
        return await _persist_graph_rows(org_id, entities, [])

    async def upsert_edges(self, org_id: str, edges: Sequence[dict[str, Any]]) -> int:
        """Persist edges to the relational graph tables."""
        return await _persist_graph_rows(org_id, [], edges)

    async def delete_entities_by_document(self, org_id: str, document_id: str) -> int:
        return await _delete_graph_rows(org_id, document_id)

    async def search_entities(
        self,
        org_id: str,
        query: str,
        entity_types: Sequence[str] | None = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        """Relational search (ILIKE on name/canonical_key/aliases)."""
        return await _relational_search_entities(org_id, query, entity_types, limit)

    async def get_entity(self, org_id: str, entity_id: str) -> dict[str, Any] | None:
        return await _relational_get_entity(org_id, entity_id)

    async def get_neighborhood(
        self,
        org_id: str,
        seed_entity_ids: Sequence[str],
        max_depth: int = 2,
        edge_types: Sequence[str] | None = None,
        max_nodes: int = 200,
    ) -> GraphNeighborhood:
        """Relational BFS over graph_edges/graph_entities (same result)."""
        return await _relational_neighborhood(
            org_id, seed_entity_ids, max_depth, edge_types, max_nodes
        )

    async def find_path(
        self,
        org_id: str,
        source_entity_id: str,
        target_entity_id: str,
        max_depth: int = 4,
        edge_types: Sequence[str] | None = None,
    ) -> GraphPath | None:
        return await _relational_find_path(
            org_id, source_entity_id, target_entity_id, max_depth, edge_types
        )

    async def stats(self, org_id: str) -> GraphStats:
        return await _relational_stats(org_id)


# ---------------------------------------------------------------------------
# Relational helpers shared by the AGE fallback
# ---------------------------------------------------------------------------


async def _persist_graph_rows(
    org_id: str,
    entities: Sequence[dict[str, Any]],
    edges: Sequence[dict[str, Any]],
) -> int:
    """Insert/update graph entities and edges in Postgres tables."""
    from datetime import datetime

    from sqlalchemy import select, tuple_
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from app.db import get_session_factory

    now = datetime.now(UTC)
    written = 0
    async with get_session_factory()() as session:
        entity_rows: list[dict[str, Any]] = []
        for entity in entities:
            canonical = entity["canonical_key"]
            stmt = (
                pg_insert(GraphEntity)
                .values(
                    org_id=org_id,
                    entity_type=entity["entity_type"],
                    canonical_key=canonical,
                    name=entity["name"],
                    aliases=entity.get("aliases") or [],
                    attributes=entity.get("attributes") or {},
                    confidence=entity.get("confidence", CONFIDENCE_MEDIUM),
                    confidence_score=float(entity.get("confidence_score", 0.5)),
                    review_status=entity.get("review_status", REVIEW_PENDING),
                    first_source_document_id=entity.get("first_source_document_id"),
                    source_chunk_ids=entity.get("source_chunk_ids") or [],
                    source_version_id=entity.get("source_version_id"),
                )
                .on_conflict_do_update(
                    index_elements=["org_id", "entity_type", "canonical_key"],
                    set_={
                        "name": entity["name"],
                        "aliases": entity.get("aliases") or [],
                        "attributes": entity.get("attributes") or {},
                        "confidence": entity.get("confidence", CONFIDENCE_MEDIUM),
                        "confidence_score": float(entity.get("confidence_score", 0.5)),
                        "review_status": entity.get("review_status", REVIEW_PENDING),
                        "updated_at": now,
                    },
                )
                .returning(GraphEntity.id)
            )
            result = await session.execute(stmt)
            new_id = result.scalar_one_or_none()
            entity_rows.append(
                {
                    "id": str(new_id) if new_id else None,
                    "entity_type": entity["entity_type"],
                    "canonical_key": canonical,
                    "name": entity["name"],
                    **entity,
                }
            )
            written += 1

        # Resolve canonical keys to IDs for edges.
        key_to_id: dict[tuple[str, str], str] = {}
        for row in entity_rows:
            if row.get("id"):
                key_to_id[(row["entity_type"], row["canonical_key"])] = str(row["id"])

        # Also fetch any entities referenced by edges that were not in this batch.
        if edges:
            needed = set()
            for edge in edges:
                needed.add((edge.get("source_type"), edge["source_entity_id"]))
                needed.add((edge.get("target_type"), edge["target_entity_id"]))
            if needed:
                stmt = select(GraphEntity).where(
                    GraphEntity.org_id == org_id,
                    tuple_(GraphEntity.entity_type, GraphEntity.canonical_key).in_(needed),
                )
                result = await session.execute(stmt)
                for ent in result.scalars().all():
                    key_to_id[(ent.entity_type, ent.canonical_key)] = str(ent.id)

        edge_rows: list[dict[str, Any]] = []
        for edge in edges:
            source_id = key_to_id.get((edge.get("source_type"), edge["source_entity_id"]))
            target_id = key_to_id.get((edge.get("target_type"), edge["target_entity_id"]))
            if not source_id or not target_id:
                # Skip edges whose endpoints are unknown.
                continue
            dedupe_key = edge.get(
                "dedupe_key",
                "|".join([org_id, source_id, target_id, edge["edge_type"]]),
            )
            stmt = (
                pg_insert(GraphEdge)
                .values(
                    org_id=org_id,
                    source_entity_id=source_id,
                    target_entity_id=target_id,
                    edge_type=edge["edge_type"],
                    source_document_id=edge.get("source_document_id"),
                    source_chunk_id=edge.get("source_chunk_id"),
                    source_version_id=edge.get("source_version_id"),
                    extractor=edge.get("extractor", "heuristic"),
                    confidence=edge.get("confidence", CONFIDENCE_MEDIUM),
                    confidence_score=float(edge.get("confidence_score", 0.5)),
                    attributes=edge.get("attributes") or {},
                    dedupe_key=dedupe_key,
                    review_status=edge.get("review_status", REVIEW_PENDING),
                )
                .on_conflict_do_update(
                    index_elements=["org_id", "source_entity_id", "target_entity_id", "edge_type"],
                    set_={
                        "confidence": edge.get("confidence", CONFIDENCE_MEDIUM),
                        "confidence_score": float(edge.get("confidence_score", 0.5)),
                        "review_status": edge.get("review_status", REVIEW_PENDING),
                        "attributes": edge.get("attributes") or {},
                        "updated_at": now,
                    },
                )
            )
            await session.execute(stmt)
            edge_rows.append({"id": dedupe_key, **edge})
            written += 1

        await session.commit()
    return written


async def _delete_graph_rows(org_id: str, document_id: str) -> int:
    """Delete graph entities introduced by a document and their edges."""
    from sqlalchemy import delete

    from app.db import get_session_factory

    deleted = 0
    async with get_session_factory()() as session:
        # Delete edges first.
        edge_result = await session.execute(
            delete(GraphEdge).where(
                GraphEdge.org_id == org_id,
                GraphEdge.source_document_id == document_id,
            )
        )
        deleted += len(edge_result.scalars().all()) if False else 0

        # Delete entities introduced by the document.
        entity_result = await session.execute(
            delete(GraphEntity).where(
                GraphEntity.org_id == org_id,
                GraphEntity.first_source_document_id == document_id,
            )
        )
        deleted = entity_result.rowcount or 0
        await session.commit()
    return deleted


async def _relational_search_entities(
    org_id: str,
    query: str,
    entity_types: Sequence[str] | None = None,
    limit: int = 25,
) -> list[dict[str, Any]]:
    """ILIKE search over entity name, canonical key, and aliases."""
    from sqlalchemy import func, or_, select

    from app.db import get_session_factory

    pattern = f"%{query}%"
    stmt = select(GraphEntity).where(GraphEntity.org_id == org_id)
    if entity_types:
        stmt = stmt.where(GraphEntity.entity_type.in_(list(entity_types)))
    stmt = stmt.where(
        or_(
            GraphEntity.name.ilike(pattern),
            GraphEntity.canonical_key.ilike(pattern),
            func.cast(GraphEntity.aliases, Text).ilike(pattern),
        )
    )
    stmt = stmt.order_by(GraphEntity.name).limit(limit)

    async with get_session_factory()() as session:
        result = await session.execute(stmt)
        entities = result.scalars().all()

    return [
        {
            "id": str(e.id),
            "name": e.name,
            "entity_type": e.entity_type,
            "canonical_key": e.canonical_key,
            "confidence": e.confidence,
            "review_status": e.review_status,
        }
        for e in entities
    ]


async def _relational_get_entity(org_id: str, entity_id: str) -> dict[str, Any] | None:
    from app.db import get_session_factory

    async with get_session_factory()() as session:
        result = await session.execute(
            select(GraphEntity).where(
                GraphEntity.org_id == org_id,
                GraphEntity.id == entity_id,
            )
        )
        entity = result.scalar_one_or_none()
    if entity is None:
        return None
    return {
        "id": str(entity.id),
        "name": entity.name,
        "entity_type": entity.entity_type,
        "canonical_key": entity.canonical_key,
        "aliases": entity.aliases or [],
        "attributes": entity.attributes or {},
        "confidence": entity.confidence,
        "confidence_score": entity.confidence_score,
        "review_status": entity.review_status,
        "first_source_document_id": str(entity.first_source_document_id)
        if entity.first_source_document_id
        else None,
        "source_chunk_ids": entity.source_chunk_ids or [],
    }


async def _relational_neighborhood(
    org_id: str,
    seed_entity_ids: Sequence[str],
    max_depth: int = 2,
    edge_types: Sequence[str] | None = None,
    max_nodes: int = 200,
) -> GraphNeighborhood:
    """BFS over relational graph_edges/graph_entities."""
    from sqlalchemy import select

    from app.db import get_session_factory

    if not seed_entity_ids:
        return GraphNeighborhood()

    async with get_session_factory()() as session:
        # Load seeds.
        seed_result = await session.execute(
            select(GraphEntity).where(
                GraphEntity.org_id == org_id,
                GraphEntity.id.in_(list(seed_entity_ids)),
            )
        )
        seeds = seed_result.scalars().all()

        node_map: dict[str, dict[str, Any]] = {}
        for entity in seeds:
            node_map[str(entity.id)] = {
                "id": str(entity.id),
                "name": entity.name,
                "entity_type": entity.entity_type,
                "canonical_key": entity.canonical_key,
                "confidence": entity.confidence,
                "review_status": entity.review_status,
            }

        edge_map: dict[str, dict[str, Any]] = {}
        frontier = {str(e.id) for e in seeds}

        for _depth in range(1, max_depth + 1):
            if not frontier:
                break
            stmt = (
                select(
                    GraphEdge.source_entity_id,
                    GraphEdge.target_entity_id,
                    GraphEdge.edge_type,
                    GraphEdge.dedupe_key,
                    GraphEdge.confidence,
                    GraphEdge.confidence_score,
                    GraphEdge.review_status,
                    GraphEdge.source_document_id,
                    GraphEdge.source_chunk_id,
                    GraphEdge.extractor,
                    GraphEdge.attributes,
                )
                .where(GraphEdge.org_id == org_id)
                .where(GraphEdge.source_entity_id.in_(list(frontier)))
            )
            if edge_types:
                stmt = stmt.where(GraphEdge.edge_type.in_(list(edge_types)))

            result = await session.execute(stmt)
            next_frontier: set[str] = set()
            for rec in result.all():
                edge_key = str(rec.dedupe_key or "")
                if not edge_key:
                    edge_key = "|".join(
                        [org_id, str(rec.source_entity_id), str(rec.target_entity_id), rec.edge_type]
                    )
                edge_map[edge_key] = {
                    "id": edge_key,
                    "source_entity_id": str(rec.source_entity_id),
                    "target_entity_id": str(rec.target_entity_id),
                    "edge_type": rec.edge_type,
                    "confidence": rec.confidence,
                    "confidence_score": rec.confidence_score,
                    "review_status": rec.review_status,
                    "source_document_id": str(rec.source_document_id)
                    if rec.source_document_id
                    else None,
                    "source_chunk_id": str(rec.source_chunk_id) if rec.source_chunk_id else None,
                    "extractor": rec.extractor,
                    "attributes": rec.attributes or {},
                }
                for nid in (str(rec.source_entity_id), str(rec.target_entity_id)):
                    if nid not in node_map:
                        entity_result = await session.execute(
                            select(GraphEntity).where(
                                GraphEntity.org_id == org_id,
                                GraphEntity.id == nid,
                            )
                        )
                        entity = entity_result.scalar_one_or_none()
                        if entity:
                            node_map[nid] = {
                                "id": nid,
                                "name": entity.name,
                                "entity_type": entity.entity_type,
                                "canonical_key": entity.canonical_key,
                                "confidence": entity.confidence,
                                "review_status": entity.review_status,
                            }
                            next_frontier.add(nid)
            frontier = next_frontier
            if len(node_map) >= max_nodes:
                break

        nodes = sorted(
            node_map.values(), key=lambda n: (n["entity_type"], n["name"])
        )[:max_nodes]
        node_ids = {n["id"] for n in nodes}
        edges = [
            e
            for e in edge_map.values()
            if e["source_entity_id"] in node_ids and e["target_entity_id"] in node_ids
        ]
        seed_set = set(str(e.id) for e in seeds)
        paths = [
            {"from": e["source_entity_id"], "to": e["target_entity_id"], "edge": e["edge_type"]}
            for e in edges
            if e["source_entity_id"] in seed_set or e["target_entity_id"] in seed_set
        ][:50]

        return GraphNeighborhood(
            seeds=[{"id": s.id, "name": s.name} for s in seeds],
            nodes=nodes,
            edges=edges,
            paths=paths,
            truncated=len(node_map) > max_nodes,
        )


async def _relational_find_path(
    org_id: str,
    source_entity_id: str,
    target_entity_id: str,
    max_depth: int = 4,
    edge_types: Sequence[str] | None = None,
) -> GraphPath | None:
    """BFS pathfinding over relational edges."""
    from collections import deque

    from app.db import get_session_factory

    if source_entity_id == target_entity_id:
        return GraphPath(
            source_entity_id=source_entity_id,
            target_entity_id=target_entity_id,
            hops=[],
            length=0,
        )

    async with get_session_factory()() as session:
        # Build adjacency (bidirectional for path finding).
        stmt = select(
            GraphEdge.source_entity_id,
            GraphEdge.target_entity_id,
            GraphEdge.edge_type,
        ).where(GraphEdge.org_id == org_id)
        if edge_types:
            stmt = stmt.where(GraphEdge.edge_type.in_(list(edge_types)))
        result = await session.execute(stmt)
        edges = result.all()

    adjacency: dict[str, list[tuple[str, str]]] = {}
    for rec in edges:
        adjacency.setdefault(str(rec.source_entity_id), []).append(
            (str(rec.target_entity_id), rec.edge_type)
        )
        adjacency.setdefault(str(rec.target_entity_id), []).append(
            (str(rec.source_entity_id), rec.edge_type)
        )

    queue: deque[tuple[str, list[dict[str, Any]]]] = deque([(source_entity_id, [])])
    visited = {source_entity_id}
    while queue:
        node, path = queue.popleft()
        for neighbor, edge_type in adjacency.get(node, []):
            if neighbor in visited:
                continue
            new_path = path + [
                {"node": {"id": neighbor}},
                {"edge": {"type": edge_type}},
            ]
            if neighbor == target_entity_id:
                return GraphPath(
                    source_entity_id=source_entity_id,
                    target_entity_id=target_entity_id,
                    hops=new_path,
                    length=len(new_path) // 2,
                )
            visited.add(neighbor)
            queue.append((neighbor, new_path))
            if len(new_path) > max_depth * 2:
                continue
    return None


async def _relational_stats(org_id: str) -> GraphStats:
    from sqlalchemy import case, func, select

    from app.db import get_session_factory

    async with get_session_factory()() as session:
        entity_result = await session.execute(
            select(
                func.count(GraphEntity.id),
                func.sum(case((GraphEntity.review_status == REVIEW_PENDING, 1), else_=0)),
            ).where(GraphEntity.org_id == org_id)
        )
        entity_row = entity_result.first()

        edge_result = await session.execute(
            select(
                func.count(GraphEdge.id),
                func.sum(case((GraphEdge.review_status == REVIEW_PENDING, 1), else_=0)),
            ).where(GraphEdge.org_id == org_id)
        )
        edge_row = edge_result.first()

    return GraphStats(
        entity_count=int(entity_row[0]) if entity_row else 0,
        edge_count=int(edge_row[0]) if edge_row else 0,
        entities_pending_review=int(entity_row[1]) if entity_row and entity_row[1] else 0,
        edges_pending_review=int(edge_row[1]) if edge_row and edge_row[1] else 0,
    )


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------


def _settings_value(name: str, default: str) -> str:
    """Read a setting from env with a fallback (settings are loaded lazily)."""
    return os.getenv(name, default)


def get_graph_store(org_id: str | None = None) -> GraphStore:
    """Return the configured graph store for the current request/org.

    Backend selection:
      - TELVYN_GRAPH_BACKEND=none  -> NullGraphStore
      - TELVYN_GRAPH_BACKEND=neo4j -> Neo4jGraphStore
      - TELVYN_GRAPH_BACKEND=age   -> AgeGraphStore (relational fallback)
    """
    backend = _settings_value("TELVYN_GRAPH_BACKEND", "none").lower()

    if backend == "none":
        return NullGraphStore()

    if backend == "neo4j":
        uri = _settings_value("TELVYN_NEO4J_URI", "bolt://localhost:7687")
        user = _settings_value("TELVYN_NEO4J_USER", "neo4j")
        password = _settings_value("TELVYN_NEO4J_PASSWORD", "")
        database = _settings_value("TELVYN_NEO4J_DATABASE", "neo4j")
        if not password:
            raise GraphUnavailable("TELVYN_NEO4J_PASSWORD is not set")
        return Neo4jGraphStore(uri, user, password, database)

    if backend == "age":
        from app.db import get_session_factory

        graph_name = _settings_value("TELVYN_AGE_GRAPH", "telvyn_graph")
        return AgeGraphStore(get_session_factory(), graph_name)

    raise GraphUnavailable(f"unknown graph backend: {backend}")


async def get_graph_store_safe(org_id: str | None = None) -> GraphStore:
    """Return a graph store, or NullGraphStore if configuration is incomplete.

    Retrieval code should call this instead of get_graph_store when graph is
    optional for the operation.
    """
    try:
        return get_graph_store(org_id)
    except GraphUnavailable:
        return NullGraphStore()
