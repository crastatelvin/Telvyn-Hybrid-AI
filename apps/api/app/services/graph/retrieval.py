"""Graph retrieval: entity linking + neighborhood expansion.

Retrieval strategy (per IMPLEMENTATION_PLAN.md §7):
  1. Entity linking: map query terms to graph entities.
  2. 1-2 hop neighborhood expansion with optional edge-type filters.
  3. Combine graph candidates with vector/FTS candidates at the caller.
  4. Graph path citations and provenance.

The graph store is optional: when disabled or unavailable, graph-aware
retrieval returns empty candidates and the caller falls back to hybrid
vector + FTS.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from app.services.graph.store import (
    GraphNeighborhood,
    GraphPath,
    GraphStats,
    GraphStore,
    get_graph_store_safe,
)

logger = logging.getLogger("app.graph.retrieval")

# ---------------------------------------------------------------------------
# DTOs
# ---------------------------------------------------------------------------


@dataclass
class EntityLink:
    """A query term mapped to one or more graph entities."""

    term: str
    entities: list[dict[str, Any]] = field(default_factory=list)
    score: float = 0.0


@dataclass
class GraphRetrievalResult:
    """Graph candidates plus provenance for a query."""

    entities: list[dict[str, Any]] = field(default_factory=list)
    edges: list[dict[str, Any]] = field(default_factory=list)
    paths: list[dict[str, Any]] = field(default_factory=list)
    neighborhood: GraphNeighborhood | None = None
    # Text snippets derived from entity attributes for context assembly.
    context_text: str = ""
    # Human-readable "why this answer?" summary.
    path_summary: str = ""
    stats: GraphStats | None = None
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Entity linking
# ---------------------------------------------------------------------------

# Token patterns that are likely entity names (camelCase, kebab, snake, or
# capitalized multi-word phrases).
_TOKEN_PATTERN = re.compile(r"[A-Za-z_][\w.-]*")


def _candidate_terms(query: str, *, max_terms: int = 12) -> list[str]:
    """Extract candidate entity-name tokens from a query."""
    terms: list[str] = []
    seen: set[str] = set()

    # Whole query as a phrase (helps with multi-word entity names).
    phrase = query.strip()
    if phrase and len(phrase) <= 200:
        terms.append(phrase)
        seen.add(phrase.lower())

    # CamelCase splits (e.g. "apiGateway" -> "api", "gateway").
    for match in _TOKEN_PATTERN.finditer(query):
        token = match.group(0)
        if token.lower() in seen:
            continue
        seen.add(token.lower())
        terms.append(token)
        # Camel-case split.
        parts = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z][a-z]|\b|$)", token)
        if len(parts) > 1:
            for part in parts:
                if part.lower() in seen:
                    continue
                seen.add(part.lower())
                terms.append(part)
        # Kebab/snake splits.
        if "-" in token or "_" in token:
            for part in re.split(r"[-_]", token):
                if part.lower() in seen:
                    continue
                seen.add(part.lower())
                terms.append(part)

    # Limit to the most promising terms (shortest + most specific first).
    terms = [t for t in terms if len(t) >= 2]
    # Prefer terms that look like entity identifiers.
    terms.sort(key=lambda t: (len(t), t.lower()))
    return terms[:max_terms]


async def link_entities(
    store: GraphStore,
    org_id: str,
    query: str,
    *,
    entity_types: Sequence[str] | None = None,
    max_entities: int = 20,
) -> list[EntityLink]:
    """Link query terms to graph entities via full-text/prefix search."""
    terms = _candidate_terms(query)
    links: list[EntityLink] = []

    for term in terms:
        try:
            entities = await store.search_entities(
                org_id,
                term,
                entity_types=entity_types,
                limit=10,
            )
        except Exception as exc:
            logger.warning("entity search failed for term %r: %s", term, exc)
            continue
        if not entities:
            continue

        # Score entities by name/alias similarity to the term.
        scored: list[tuple[float, dict[str, Any]]] = []
        term_norm = term.strip().lower()
        for entity in entities:
            score = 0.0
            name = entity.get("name") or ""
            canonical = entity.get("canonical_key") or ""
            if name.lower() == term_norm:
                score = 1.0
            elif term_norm in name.lower() or name.lower() in term_norm:
                score = 0.7
            elif canonical.lower() == term_norm:
                score = 0.95
            elif term_norm in canonical.lower():
                score = 0.6
            else:
                # Alias match.
                for alias in entity.get("aliases") or []:
                    if alias.lower() == term_norm:
                        score = 1.0
                        break
                    if term_norm in alias.lower() or alias.lower() in term_norm:
                        score = 0.6
                        break
            if score > 0:
                scored.append((score, entity))

        scored.sort(key=lambda item: item[0], reverse=True)
        top = [entity for _, entity in scored[:5]]
        if top:
            links.append(
                EntityLink(
                    term=term,
                    entities=top,
                    score=scored[0][0],
                )
            )

    # Deduplicate by entity id and sort by best score.
    best_by_id: dict[str, tuple[float, dict[str, Any]]] = {}
    for link in links:
        for entity in link.entities:
            entity_id = entity.get("id")
            if not entity_id:
                continue
            if entity_id not in best_by_id or link.score > best_by_id[entity_id][0]:
                best_by_id[entity_id] = (link.score, entity)

    ranked = sorted(best_by_id.values(), key=lambda item: item[0], reverse=True)
    return [
        EntityLink(term="", entities=[entity], score=score)
        for score, entity in ranked[:max_entities]
    ]


# ---------------------------------------------------------------------------
# Neighborhood expansion
# ---------------------------------------------------------------------------


async def expand_neighborhood(
    store: GraphStore,
    org_id: str,
    entity_ids: Sequence[str],
    *,
    max_depth: int = 2,
    edge_types: Sequence[str] | None = None,
    max_nodes: int = 200,
) -> GraphNeighborhood:
    """Fetch the neighborhood around seed entities (BFS)."""
    return await store.get_neighborhood(
        org_id,
        entity_ids,
        max_depth=max_depth,
        edge_types=edge_types,
        max_nodes=max_nodes,
    )


# ---------------------------------------------------------------------------
# Path finding
# ---------------------------------------------------------------------------


async def find_path_between(
    store: GraphStore,
    org_id: str,
    source_entity_id: str,
    target_entity_id: str,
    *,
    max_depth: int = 4,
    edge_types: Sequence[str] | None = None,
) -> GraphPath | None:
    """Find a shortest path between two entities."""
    return await store.find_path(
        org_id,
        source_entity_id,
        target_entity_id,
        max_depth=max_depth,
        edge_types=edge_types,
    )


# ---------------------------------------------------------------------------
# Context assembly
# ---------------------------------------------------------------------------


def _entity_to_text(entity: dict[str, Any]) -> str:
    """Render an entity as a short context line."""
    parts = [f"{entity.get('entity_type', 'Entity')}: {entity.get('name', entity.get('canonical_key', 'unknown'))}"]
    attributes = entity.get("attributes") or {}
    if attributes:
        # Include a small, stable subset of attributes for context.
        stable_keys = ("kind", "image", "team", "owner", "version", "namespace", "environment")
        subset = {k: attributes[k] for k in stable_keys if k in attributes}
        if subset:
            parts.append(" (" + ", ".join(f"{k}={v}" for k, v in subset.items()) + ")")
    confidence = entity.get("confidence")
    if confidence:
        parts.append(f" [confidence={confidence}]")
    return " ".join(parts)


def _edge_to_text(edge: dict[str, Any]) -> str:
    """Render an edge as a short relationship line."""
    source = edge.get("source_entity_id") or "?"
    target = edge.get("target_entity_id") or "?"
    edge_type = edge.get("edge_type", "RELATES_TO")
    confidence = edge.get("confidence")
    suffix = f" [confidence={confidence}]" if confidence else ""
    return f"{source} --{edge_type}--> {target}{suffix}"


def assemble_context(
    neighborhood: GraphNeighborhood,
    *,
    max_entities: int = 40,
    max_edges: int = 60,
) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Build context text + entity/edge lists from a neighborhood.

    Returns (context_text, entities, edges).
    """
    entities = list(neighborhood.nodes)[:max_entities]
    edges = list(neighborhood.edges)[:max_edges]

    lines: list[str] = ["Graph context:"]
    lines.extend(_entity_to_text(e) for e in entities)
    lines.append("")
    lines.extend(_edge_to_text(e) for e in edges)
    return "\n".join(lines), entities, edges


def summarize_paths(paths: Sequence[dict[str, Any]]) -> str:
    """Build a human-readable summary of graph paths for the UI."""
    if not paths:
        return ""
    parts: list[str] = []
    for path in paths[:10]:
        if isinstance(path, dict):
            parts.append(
                f"{path.get('from', '?')} --{path.get('edge', 'RELATES_TO')}--> {path.get('to', '?')}"
            )
    return "; ".join(parts)


# ---------------------------------------------------------------------------
# Top-level retrieval
# ---------------------------------------------------------------------------


async def retrieve_graph_context(
    query: str,
    *,
    org_id: str,
    entity_types: Sequence[str] | None = None,
    edge_types: Sequence[str] | None = None,
    max_depth: int = 2,
    max_nodes: int = 200,
    max_entities: int = 40,
    max_edges: int = 60,
) -> GraphRetrievalResult:
    """Link query entities, expand the neighborhood, and assemble context.

    Returns an empty result (with warnings) when the graph is disabled or
    unavailable, so callers can fall back to hybrid retrieval.
    """
    result = GraphRetrievalResult()
    store = await get_graph_store_safe(org_id)
    if store.name == "none":
        result.warnings.append("graph disabled (TELVYN_GRAPH_BACKEND=none)")
        return result

    try:
        healthy = await store.health()
        if not healthy:
            result.warnings.append("graph backend unavailable")
            return result
    except Exception as exc:
        result.warnings.append(f"graph health check failed: {exc}")
        return result

    try:
        links = await link_entities(
            store,
            org_id,
            query,
            entity_types=entity_types,
            max_entities=20,
        )
        if not links:
            return result

        entity_ids = [entity["id"] for link in links for entity in link.entities]
        # De-duplicate while preserving order.
        seen: set[str] = set()
        ordered_entity_ids: list[str] = []
        for entity_id in entity_ids:
            if entity_id not in seen:
                seen.add(entity_id)
                ordered_entity_ids.append(entity_id)
        if not ordered_entity_ids:
            return result

        neighborhood = await expand_neighborhood(
            store,
            org_id,
            ordered_entity_ids,
            max_depth=max_depth,
            edge_types=edge_types,
            max_nodes=max_nodes,
        )

        context_text, entities, edges = assemble_context(
            neighborhood,
            max_entities=max_entities,
            max_edges=max_edges,
        )

        result.entities = entities
        result.edges = edges
        result.neighborhood = neighborhood
        result.context_text = context_text
        result.path_summary = summarize_paths(neighborhood.paths)

        # Try to enrich with paths between the top-linked entities.
        if len(links) >= 2:
            first = links[0].entities[0]
            second = links[1].entities[0]
            path = await find_path_between(
                store,
                org_id,
                first["id"],
                second["id"],
                max_depth=max_depth + 1,
                edge_types=edge_types,
            )
            if path:
                result.paths.append(
                    {
                        "source": first["id"],
                        "target": second["id"],
                        "length": path.length,
                        "hops": path.hops,
                    }
                )

        # Best-effort stats for the health panel.
        try:
            result.stats = await store.stats(org_id)
        except Exception:
            result.stats = None

        return result

    except Exception as exc:
        logger.exception("graph retrieval failed for org %s", org_id)
        result.warnings.append(f"graph retrieval failed: {exc}")
        return result
