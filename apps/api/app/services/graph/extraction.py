"""Graph extraction pipeline: entity/edge discovery from documents.

Pipeline order (per IMPLEMENTATION_PLAN.md §7):
  1. Structured sources first (YAML manifests, repo metadata, CMDB exports).
  2. LLM extraction for unstructured docs with strict JSON schema.
  3. Entity resolution: canonical keys, aliases, merge/split review.
  4. Human review queue for low-confidence edges.
  5. Incremental updates keyed by document version.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from app.services.graph.models import (
    CONFIDENCE_HIGH,
    CONFIDENCE_LOW,
    CONFIDENCE_MEDIUM,
    EDGE_TYPES,
    ENTITY_TYPES,
    REVIEW_PENDING,
    confidence_rank,
)
from app.services.graph.store import GraphStore, get_graph_store_safe

logger = logging.getLogger("app.graph.extraction")

# ---------------------------------------------------------------------------
# Structured source extraction (no LLM needed)
# ---------------------------------------------------------------------------

# Kubernetes-style YAML manifest patterns for common entity hints.
_K8S_PATTERNS = {
    "Service": r"^kind:\s*Service\s*$",
    "Deployment": r"^kind:\s*Deployment\s*$",
    "StatefulSet": r"^kind:\s*StatefulSet\s*$",
    "ConfigMap": r"^kind:\s*ConfigMap\s*$",
    "Secret": r"^kind:\s*Secret\s*$",
    "Namespace": r"^kind:\s*Namespace\s*$",
}

# Dependency declaration patterns (e.g. docker-compose, package manifests)
_DEPENDENCY_PATTERNS = {
    "depends_on": r"depends_on\s*:\s*",
    "requires": r"requires\s*:\s*",
    "uses": r"uses\s*:\s*",
    "call": r"call[s]?\s*:\s*",
    "client": r"client\s*:\s*",
}

# Ownership patterns (team/service ownership)
_OWNERSHIP_PATTERNS = {
    "owner": r"owner\s*:\s*",
    "team": r"team\s*:\s*",
    "maintained_by": r"maintained_by\s*:\s*",
    "slo_owner": r"slo_owner\s*:\s*",
}


@dataclass
class StructuredExtraction:
    """Entities and edges extracted from structured sources (YAML/manifests)."""

    entities: list[dict[str, Any]] = field(default_factory=list)
    edges: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _slugify(value: str) -> str:
    """Canonical key from a human name: lowercase, dashes for spaces."""
    value = value.strip().lower()
    value = re.sub(r"[^a-z0-9]+", "-", value)
    return value.strip("-") or value


def _parse_yaml_documents(text: str) -> list[dict[str, Any]]:
    """Very small YAML document splitter for Kubernetes manifests.

    Full YAML parsing is done by the caller; this returns top-level
    documents split on '---' for manifest-style files.
    """
    documents: list[dict[str, Any]] = []
    current: list[str] = []
    for line in text.splitlines():
        if line.strip() == "---":
            if current:
                documents.append("\n".join(current))
                current = []
        else:
            current.append(line)
    if current:
        documents.append("\n".join(current))
    return documents


def extract_structured(
    text: str,
    document_id: str,
    *,
    source_chunk_id: str | None = None,
) -> StructuredExtraction:
    """Extract entities/edges from structured text (YAML, manifests, CMDB).

    Returns a StructuredExtraction with canonical keys and confidence hints.
    """
    result = StructuredExtraction()
    if not text or not text.strip():
        return result

    documents = _parse_yaml_documents(text)
    seen_entities: dict[tuple[str, str], dict[str, Any]] = {}

    for doc_text in documents:
        stripped = doc_text.strip()
        if not stripped:
            continue

        # Detect Kubernetes-style manifest
        kind_match = re.search(r"^kind:\s*(\w+)\s*$", stripped, re.MULTILINE)
        metadata_name = re.search(
            r"^\s*name:\s*['\"]?([^'\"\n]+)['\"]?\s*$", stripped, re.MULTILINE
        )
        if kind_match and metadata_name:
            kind = kind_match.group(1)
            name = metadata_name.group(1).strip()
            entity_type = _map_k8s_kind(kind)
            if entity_type:
                key = (entity_type, _slugify(name))
                if key not in seen_entities:
                    entity = {
                        "entity_type": entity_type,
                        "canonical_key": _slugify(name),
                        "name": name,
                        "aliases": [name],
                        "attributes": {
                            "kind": kind,
                            "source": "k8s-manifest",
                        },
                        "confidence": CONFIDENCE_HIGH,
                        "confidence_score": 0.95,
                        "first_source_document_id": document_id,
                        "source_chunk_ids": [source_chunk_id] if source_chunk_id else [],
                    }
                    seen_entities[key] = entity
                    result.entities.append(entity)

                # Look for dependencies (e.g. env var references, image names)
                image_match = re.search(r"image:\s*['\"]?([^'\"\s]+)", stripped)
                if image_match:
                    image = image_match.group(1)
                    if "@" in image or "/" in image:
                        # Registry/repo name as a potential Service/Project ref
                        repo = image.split("/")[-1].split(":")[0]
                        dep_key = ("Service", _slugify(repo))
                        if dep_key not in seen_entities:
                            dep_entity = {
                                "entity_type": "Service",
                                "canonical_key": _slugify(repo),
                                "name": repo,
                                "aliases": [image],
                                "attributes": {"image": image, "source": "k8s-manifest"},
                                "confidence": CONFIDENCE_MEDIUM,
                                "confidence_score": 0.7,
                                "first_source_document_id": document_id,
                                "source_chunk_ids": [source_chunk_id] if source_chunk_id else [],
                            }
                            seen_entities[dep_key] = dep_entity
                            result.entities.append(dep_entity)

                # Look for depends_on / environment references
                for pattern_name, pattern in _DEPENDENCY_PATTERNS.items():
                    for match in re.finditer(pattern + r"['\"]?([^'\"\s,]+)", stripped):
                        dep_name = match.group(1).strip()
                        dep_key = ("Service", _slugify(dep_name))
                        if dep_key not in seen_entities:
                            dep_entity = {
                                "entity_type": "Service",
                                "canonical_key": _slugify(dep_name),
                                "name": dep_name,
                                "aliases": [dep_name],
                                "attributes": {"source": "k8s-manifest", "relation": pattern_name},
                                "confidence": CONFIDENCE_MEDIUM,
                                "confidence_score": 0.75,
                                "first_source_document_id": document_id,
                                "source_chunk_ids": [source_chunk_id] if source_chunk_id else [],
                            }
                            seen_entities[dep_key] = dep_entity
                            result.entities.append(dep_entity)
                        result.edges.append(
                            {
                                "source_entity_id": _slugify(name),
                                "source_type": entity_type,
                                "target_entity_id": _slugify(dep_name),
                                "target_type": "Service",
                                "edge_type": "DEPENDS_ON",
                                "extractor": "structured-k8s",
                                "confidence": CONFIDENCE_MEDIUM,
                                "confidence_score": 0.75,
                                "attributes": {"relation": pattern_name},
                            }
                        )

    # CMDB-style / key-value ownership: team=<team>, owner=<person>
    for pattern_name, pattern in _OWNERSHIP_PATTERNS.items():
        for match in re.finditer(pattern + r"['\"]?([^'\"\n]+)['\"]?", text, re.IGNORECASE):
            value = match.group(1).strip()
            if not value:
                continue
            if pattern_name == "team":
                team_key = ("Team", _slugify(value))
                if team_key not in seen_entities:
                    team_entity = {
                        "entity_type": "Team",
                        "canonical_key": _slugify(value),
                        "name": value,
                        "aliases": [value],
                        "attributes": {"source": "cmdb/ownership"},
                        "confidence": CONFIDENCE_MEDIUM,
                        "confidence_score": 0.7,
                        "first_source_document_id": document_id,
                        "source_chunk_ids": [source_chunk_id] if source_chunk_id else [],
                    }
                    seen_entities[team_key] = team_entity
                    result.entities.append(team_entity)
                result.edges.append(
                    {
                        "source_entity_id": _slugify(text[:200]),  # placeholder; real code resolves from context
                        "source_type": "Document",
                        "target_entity_id": _slugify(value),
                        "target_type": "Team",
                        "edge_type": "OWNS",
                        "extractor": "structured-ownership",
                        "confidence": CONFIDENCE_MEDIUM,
                        "confidence_score": 0.7,
                        "attributes": {"field": pattern_name},
                    }
                )
            elif pattern_name == "owner":
                person_key = ("Person", _slugify(value))
                if person_key not in seen_entities:
                    person_entity = {
                        "entity_type": "Person",
                        "canonical_key": _slugify(value),
                        "name": value,
                        "aliases": [value],
                        "attributes": {"source": "cmdb/ownership"},
                        "confidence": CONFIDENCE_MEDIUM,
                        "confidence_score": 0.7,
                        "first_source_document_id": document_id,
                        "source_chunk_ids": [source_chunk_id] if source_chunk_id else [],
                    }
                    seen_entities[person_key] = person_entity
                    result.entities.append(person_entity)
                result.edges.append(
                    {
                        "source_entity_id": _slugify(text[:200]),
                        "source_type": "Document",
                        "target_entity_id": _slugify(value),
                        "target_type": "Person",
                        "edge_type": "AUTHORED_BY",
                        "extractor": "structured-ownership",
                        "confidence": CONFIDENCE_MEDIUM,
                        "confidence_score": 0.7,
                        "attributes": {"field": pattern_name},
                    }
                )

    # Attach document_id to edges for provenance
    for edge in result.edges:
        edge["source_document_id"] = document_id
        if source_chunk_id:
            edge["source_chunk_id"] = source_chunk_id

    return result


def _map_k8s_kind(kind: str) -> str | None:
    """Map Kubernetes kind to a graph entity type."""
    mapping = {
        "Service": "Service",
        "Deployment": "Service",
        "StatefulSet": "Service",
        "DaemonSet": "Service",
        "Namespace": "Environment",
        "ConfigMap": "Policy",
        "Secret": "Policy",
        "PersistentVolumeClaim": "Environment",
    }
    return mapping.get(kind)


# ---------------------------------------------------------------------------
# LLM extraction (structured JSON schema)
# ---------------------------------------------------------------------------

# Strict JSON schema for LLM extraction output. The LLM must return only JSON
# conforming to this schema (we validate and discard invalid responses).
LLM_EXTRACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "entities": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "entity_type": {"enum": list(ENTITY_TYPES)},
                    "canonical_key": {"type": "string", "minLength": 1},
                    "name": {"type": "string", "minLength": 1},
                    "aliases": {"type": "array", "items": {"type": "string"}},
                    "attributes": {"type": "object"},
                    "confidence": {"enum": [CONFIDENCE_HIGH, CONFIDENCE_MEDIUM, CONFIDENCE_LOW]},
                    "confidence_score": {"type": "number", "minimum": 0, "maximum": 1},
                },
                "required": ["entity_type", "canonical_key", "name", "confidence", "confidence_score"],
            },
        },
        "edges": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "source_entity_id": {"type": "string", "minLength": 1},
                    "source_type": {"enum": list(ENTITY_TYPES)},
                    "target_entity_id": {"type": "string", "minLength": 1},
                    "target_type": {"enum": list(ENTITY_TYPES)},
                    "edge_type": {"enum": list(EDGE_TYPES)},
                    "extractor": {"type": "string"},
                    "confidence": {"enum": [CONFIDENCE_HIGH, CONFIDENCE_MEDIUM, CONFIDENCE_LOW]},
                    "confidence_score": {"type": "number", "minimum": 0, "maximum": 1},
                    "attributes": {"type": "object"},
                },
                "required": [
                    "source_entity_id",
                    "source_type",
                    "target_entity_id",
                    "target_type",
                    "edge_type",
                    "confidence",
                    "confidence_score",
                ],
            },
        },
    },
    "required": ["entities", "edges"],
}

LLM_EXTRACTION_PROMPT = """You are a knowledge-graph extraction engine.

Given a document, extract entities and relationships. Return ONLY JSON matching this schema:
{schema}

Rules:
- canonical_key must be a slug (lowercase, dashes for spaces).
- Use exactly the entity_type and edge_type values from the schema enums.
- confidence_score must be between 0 and 1; use 0.9+ for explicit facts, 0.5-0.7 for inferred links.
- Do NOT invent entities that are not mentioned in the document.
- If no entities/edges are found, return empty arrays.
- Source document: {document_name} (version {version_id})

Document text:
{text}
"""


@dataclass
class LlmExtractionResult:
    """Normalized extraction result from an LLM call."""

    entities: list[dict[str, Any]] = field(default_factory=list)
    edges: list[dict[str, Any]] = field(default_factory=list)
    raw: dict[str, Any] | None = None
    model: str | None = None
    error: str | None = None


def _validate_extraction_payload(
    payload: dict[str, Any],
    *,
    document_id: str,
    source_chunk_id: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """Validate an LLM payload against the extraction schema.

    Returns (entities, edges, warnings). Invalid entries are dropped with warnings.
    """
    warnings: list[str] = []
    raw_entities = payload.get("entities") or []
    raw_edges = payload.get("edges") or []

    entities: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for idx, raw in enumerate(raw_entities):
        if not isinstance(raw, dict):
            warnings.append(f"entity[{idx}] is not an object")
            continue
        entity_type = raw.get("entity_type")
        canonical_key = raw.get("canonical_key")
        name = raw.get("name")
        confidence = raw.get("confidence")
        score = raw.get("confidence_score")
        if entity_type not in ENTITY_TYPES:
            warnings.append(f"entity[{idx}] invalid entity_type: {entity_type}")
            continue
        if not canonical_key or not name:
            warnings.append(f"entity[{idx}] missing canonical_key or name")
            continue
        if confidence not in (CONFIDENCE_HIGH, CONFIDENCE_MEDIUM, CONFIDENCE_LOW):
            warnings.append(f"entity[{idx}] invalid confidence: {confidence}")
            continue
        try:
            score = float(score)
        except (TypeError, ValueError):
            warnings.append(f"entity[{idx}] invalid confidence_score: {score}")
            continue
        score = max(0.0, min(1.0, score))
        key = (entity_type, canonical_key)
        if key in seen:
            # Merge aliases/attributes instead of duplicating.
            existing = next(e for e in entities if (e["entity_type"], e["canonical_key"]) == key)
            existing.setdefault("aliases", [])
            for alias in raw.get("aliases") or []:
                if alias not in existing["aliases"]:
                    existing["aliases"].append(alias)
            existing.setdefault("attributes", {})
            for k, v in (raw.get("attributes") or {}).items():
                existing["attributes"].setdefault(k, v)
            # Take the higher confidence.
            if confidence_rank.get(confidence, 0) > confidence_rank.get(existing["confidence"], 0):
                existing["confidence"] = confidence
                existing["confidence_score"] = score
            continue
        seen.add(key)
        entities.append(
            {
                "entity_type": entity_type,
                "canonical_key": canonical_key,
                "name": name,
                "aliases": raw.get("aliases") or [name],
                "attributes": raw.get("attributes") or {},
                "confidence": confidence,
                "confidence_score": score,
                "first_source_document_id": document_id,
                "source_chunk_ids": [source_chunk_id] if source_chunk_id else [],
            }
        )

    edges: list[dict[str, Any]] = []
    for idx, raw in enumerate(raw_edges):
        if not isinstance(raw, dict):
            warnings.append(f"edge[{idx}] is not an object")
            continue
        source_id = raw.get("source_entity_id")
        source_type = raw.get("source_type")
        target_id = raw.get("target_entity_id")
        target_type = raw.get("target_type")
        edge_type = raw.get("edge_type")
        confidence = raw.get("confidence")
        score = raw.get("confidence_score")
        if not source_id or not target_id:
            warnings.append(f"edge[{idx}] missing endpoint")
            continue
        if source_type not in ENTITY_TYPES or target_type not in ENTITY_TYPES:
            warnings.append(f"edge[{idx}] invalid endpoint type")
            continue
        if edge_type not in EDGE_TYPES:
            warnings.append(f"edge[{idx}] invalid edge_type: {edge_type}")
            continue
        if confidence not in (CONFIDENCE_HIGH, CONFIDENCE_MEDIUM, CONFIDENCE_LOW):
            warnings.append(f"edge[{idx}] invalid confidence: {confidence}")
            continue
        try:
            score = float(score)
        except (TypeError, ValueError):
            warnings.append(f"edge[{idx}] invalid confidence_score: {score}")
            continue
        score = max(0.0, min(1.0, score))
        edges.append(
            {
                "source_entity_id": source_id,
                "source_type": source_type,
                "target_entity_id": target_id,
                "target_type": target_type,
                "edge_type": edge_type,
                "extractor": raw.get("extractor", "llm"),
                "confidence": confidence,
                "confidence_score": score,
                "attributes": raw.get("attributes") or {},
                "source_document_id": document_id,
                **({"source_chunk_id": source_chunk_id} if source_chunk_id else {}),
            }
        )

    return entities, edges, warnings


async def extract_with_llm(
    text: str,
    *,
    document_id: str,
    document_name: str = "document",
    version_id: str | None = None,
    source_chunk_id: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    settings: Any | None = None,
) -> LlmExtractionResult:
    """Extract entities/edges via an LLM with strict JSON schema validation.

    Falls back to structured extraction when no provider is configured.
    """
    from app.config import get_settings

    effective_settings = settings or get_settings()
    schema_str = json.dumps(LLM_EXTRACTION_SCHEMA, separators=(",", ":"))
    prompt = LLM_EXTRACTION_PROMPT.format(
        schema=schema_str,
        document_name=document_name,
        version_id=version_id or "unknown",
        text=text[:60_000],  # cap prompt size
    )

    provider_name = provider or getattr(effective_settings, "GRAPH_EXTRACTION_PROVIDER", None)
    model_name = model or getattr(effective_settings, "GRAPH_EXTRACTION_MODEL", None)

    if not provider_name or not model_name:
        # No LLM configured: fall back to structured heuristics.
        structured = extract_structured(text, document_id, source_chunk_id=source_chunk_id)
        return LlmExtractionResult(
            entities=structured.entities,
            edges=structured.edges,
            model=None,
            error=None,
        )

    try:
        from app.services.providers.registry import get_provider

        provider_obj = get_provider(provider_name, effective_settings)
        if provider_obj is None:
            raise RuntimeError(f"provider not available: {provider_name}")

        # Use chat completions with JSON mode / structured output where supported.
        messages = [
            {
                "role": "system",
                "content": "You are a precise JSON-only extraction engine. Output only valid JSON.",
            },
            {"role": "user", "content": prompt},
        ]
        response = await provider_obj.chat(
            model=model_name,
            messages=messages,
            temperature=0.0,
            max_tokens=8000,
            response_format={"type": "json_object"},
        )
        content = getattr(response, "content", "") or ""
        # Some providers return arrays; handle both.
        if content.strip().startswith("["):
            content = content.strip()
        try:
            payload = json.loads(content)
        except json.JSONDecodeError:
            # Try to extract the first JSON object/array from the content.
            match = re.search(r"\{.*\}|\[.*\]", content, re.DOTALL)
            if not match:
                return LlmExtractionResult(error="LLM did not return JSON", model=model_name)
            payload = json.loads(match.group(0))

        if not isinstance(payload, dict):
            payload = {"entities": [], "edges": []}

        entities, edges, warnings = _validate_extraction_payload(
            payload,
            document_id=document_id,
            source_chunk_id=source_chunk_id,
        )
        return LlmExtractionResult(
            entities=entities,
            edges=edges,
            raw=payload,
            model=model_name,
            error=None,
        )
    except Exception as exc:
        logger.warning("LLM graph extraction failed (%s/%s): %s", provider_name, model_name, exc)
        # Fall back to structured extraction so extraction still completes.
        structured = extract_structured(text, document_id, source_chunk_id=source_chunk_id)
        return LlmExtractionResult(
            entities=structured.entities,
            edges=structured.edges,
            error=str(exc),
        )


# ---------------------------------------------------------------------------
# Entity resolution
# ---------------------------------------------------------------------------


@dataclass
class ResolutionCandidate:
    entity: dict[str, Any]
    score: float
    reason: str


def normalize_key(name: str) -> str:
    """Normalize an entity name for resolution (lowercase, strip punctuation).

    Preserves dots and hyphens so dotted version strings (e.g. service.api.v1)
    stay distinguishable; replaces whitespace/underscores with dashes.
    """
    value = name.strip().lower()
    value = re.sub(r"[^\w\s.-]", "", value)
    value = re.sub(r"[\s_]+", "-", value)
    return value.strip("-")


def suggest_resolution(
    entity: dict[str, Any],
    existing_entities: Sequence[dict[str, Any]],
    *,
    threshold: float = 0.82,
) -> ResolutionCandidate | None:
    """Suggest a merge/split target for a new entity.

    Uses exact canonical key match, then normalized name/alias similarity.
    Returns the best candidate above threshold, or None.
    """
    new_norm = normalize_key(entity["name"])
    new_aliases = {normalize_key(a) for a in entity.get("aliases") or []}

    best: ResolutionCandidate | None = None
    best_score = 0.0

    for existing in existing_entities:
        if existing["entity_type"] != entity["entity_type"]:
            continue

        # Exact canonical key match.
        if existing["canonical_key"] == entity["canonical_key"]:
            return ResolutionCandidate(
                entity=existing, score=1.0, reason="canonical_key_match"
            )

        existing_norm = normalize_key(existing["name"])
        existing_aliases = {normalize_key(a) for a in existing.get("aliases") or []}

        # Alias overlap in either direction: the new entity's aliases vs the
        # existing aliases, or the new name matching an existing alias.
        alias_overlap = len(new_aliases & existing_aliases)
        name_matches_existing_alias = new_norm in existing_aliases
        if alias_overlap or name_matches_existing_alias:
            score = 0.9
            reason = f"alias_overlap({alias_overlap})" if alias_overlap else "name_in_existing_aliases"
            if score > best_score:
                best_score = score
                best = ResolutionCandidate(entity=existing, score=score, reason=reason)
                continue

        # Normalized name similarity (simple token overlap + prefix).
        if existing_norm == new_norm:
            score = 0.95
            reason = "normalized_name_match"
        else:
            # Dice coefficient on word tokens.
            new_tokens = set(new_norm.split("-"))
            existing_tokens = set(existing_norm.split("-"))
            if new_tokens and existing_tokens:
                overlap = len(new_tokens & existing_tokens)
                union = len(new_tokens | existing_tokens)
                dice = 2 * overlap / max(1, union)
                score = 0.75 * dice
                reason = f"token_overlap({dice:.2f})"
            else:
                score = 0.0
                reason = "no_overlap"

        # Boost if the canonical keys share a meaningful prefix (e.g. api -> api-gateway).
        if score >= threshold and entity["canonical_key"].startswith(existing["canonical_key"][:4]):
            score = min(1.0, score + 0.05)
            reason += "+prefix"

        if score > best_score:
            best_score = score
            best = ResolutionCandidate(entity=existing, score=score, reason=reason)

    if best and best_score >= threshold:
        return best
    return None


def merge_entities(
    canonical: dict[str, Any],
    duplicate: dict[str, Any],
) -> dict[str, Any]:
    """Merge a duplicate entity into the canonical one (aliases + attributes)."""
    merged = dict(canonical)
    merged_aliases = list(merged.get("aliases") or [])
    for alias in duplicate.get("aliases") or []:
        if alias not in merged_aliases:
            merged_aliases.append(alias)
    merged["aliases"] = merged_aliases

    merged_attrs = dict(merged.get("attributes") or {})
    for k, v in (duplicate.get("attributes") or {}).items():
        merged_attrs.setdefault(k, v)
    merged["attributes"] = merged_attrs

    # Keep the higher confidence.
    if confidence_rank.get(duplicate.get("confidence", ""), 0) > confidence_rank.get(
        merged.get("confidence", ""), 0
    ):
        merged["confidence"] = duplicate["confidence"]
        merged["confidence_score"] = duplicate["confidence_score"]

    merged["source_chunk_ids"] = list(
        dict.fromkeys(
            (merged.get("source_chunk_ids") or []) + (duplicate.get("source_chunk_ids") or [])
        )
    )
    return merged


# ---------------------------------------------------------------------------
# Extraction run orchestrator
# ---------------------------------------------------------------------------


@dataclass
class ExtractionSummary:
    run_id: str
    document_id: str
    entities_created: int
    edges_created: int
    edges_needing_review: int
    warnings: list[str] = field(default_factory=list)
    error: str | None = None


async def run_extraction(
    document_id: str,
    *,
    org_id: str,
    workspace_id: str | None = None,
    text: str | None = None,
    document_name: str = "document",
    version_id: str | None = None,
    source_chunk_id: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    use_structured_only: bool = False,
) -> ExtractionSummary:
    """Run extraction for a document and persist entities/edges.

    Returns an ExtractionSummary. Failures are recorded in the extraction run
    row when a DB session is available; otherwise the error is surfaced.
    """
    run_id = str(uuid.uuid4())

    try:
        # 1. Get or create entities/edges via the graph store.
        store: GraphStore = await get_graph_store_safe(org_id)
        if isinstance(store, GraphStore) and store.name == "none":
            # Graph disabled: still record the run for auditing.
            return ExtractionSummary(
                run_id=run_id,
                document_id=document_id,
                entities_created=0,
                edges_created=0,
                edges_needing_review=0,
                error="graph disabled (TELVYN_GRAPH_BACKEND=none)",
            )

        # 2. Choose extraction path.
        if use_structured_only:
            structured = extract_structured(text or "", document_id, source_chunk_id=source_chunk_id)
            llm_result = LlmExtractionResult(
                entities=structured.entities,
                edges=structured.edges,
                model="structured",
            )
        else:
            llm_result = await extract_with_llm(
                text or "",
                document_id=document_id,
                document_name=document_name,
                version_id=version_id,
                source_chunk_id=source_chunk_id,
                provider=provider,
                model=model,
            )

        if llm_result.error and not llm_result.entities:
            # Extraction failed and nothing was recovered.
            return ExtractionSummary(
                run_id=run_id,
                document_id=document_id,
                entities_created=0,
                edges_created=0,
                edges_needing_review=0,
                error=llm_result.error,
            )

        # 3. Entity resolution: merge duplicates into canonical entities.
        resolved_entities = _resolve_entities(llm_result.entities)
        resolved_edges = _resolve_edges(llm_result.edges, resolved_entities)

        # 4. Persist via the graph store (upsert by canonical key).
        entities_created = await store.upsert_entities(org_id, resolved_entities)
        edges_created = await store.upsert_edges(org_id, resolved_edges)

        # 5. Count edges needing review (low confidence or pending review).
        edges_needing_review = sum(
            1
            for e in resolved_edges
            if e.get("review_status") == REVIEW_PENDING
            or e.get("confidence_score", 1.0) < 0.5
        )

        return ExtractionSummary(
            run_id=run_id,
            document_id=document_id,
            entities_created=entities_created,
            edges_created=edges_created,
            edges_needing_review=edges_needing_review,
            warnings=list(llm_result.error or []),
        )

    except Exception as exc:
        logger.exception("graph extraction failed for document %s", document_id)
        return ExtractionSummary(
            run_id=run_id,
            document_id=document_id,
            entities_created=0,
            edges_created=0,
            edges_needing_review=0,
            error=str(exc),
        )


def _resolve_entities(entities: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Resolve duplicates within the extraction batch and return canonical entities.

    Merges entities that share the same canonical key (the authoritative
    identifier), and entities with the same normalized name across buckets.
    """
    # Group by canonical key; entities in the same bucket are merged into one.
    by_canonical: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for entity in entities:
        key = (entity["entity_type"], entity["canonical_key"])
        by_canonical.setdefault(key, []).append(entity)

    resolved: list[dict[str, Any]] = []
    for (_, _canonical_key), group in by_canonical.items():
        # Merge all entities sharing the canonical key.
        canonical = dict(group[0])
        for duplicate in group[1:]:
            canonical = merge_entities(canonical, duplicate)
        resolved.append(canonical)

    # Also merge entities with the same normalized name across different
    # canonical keys (e.g. "API" and "api" as different keys for the same thing).
    by_name: dict[str, list[dict[str, Any]]] = {}
    for entity in resolved:
        name_key = normalize_key(entity["name"])
        by_name.setdefault(name_key, []).append(entity)

    final: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    for _, group in by_name.items():
        if len(group) == 1:
            final.append(group[0])
            continue
        # Merge the group into the first entity.
        canonical = dict(group[0])
        for duplicate in group[1:]:
            if id(duplicate) in seen_ids:
                continue
            canonical = merge_entities(canonical, duplicate)
        final.append(canonical)
        for item in group:
            seen_ids.add(id(item))

    return final


def _resolve_edges(
    edges: Sequence[dict[str, Any]],
    resolved_entities: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Resolve edge endpoints to canonical keys and dedupe edges."""
    # Map (type, normalized name) -> canonical entity.
    entity_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for entity in resolved_entities:
        entity_by_key[(entity["entity_type"], entity["canonical_key"])] = entity
        entity_by_key[(entity["entity_type"], normalize_key(entity["name"]))] = entity

    deduped: dict[str, dict[str, Any]] = {}
    for edge in edges:
        source = entity_by_key.get((edge["source_type"], edge["source_entity_id"]))
        target = entity_by_key.get((edge["target_type"], edge["target_entity_id"]))
        if not source or not target:
            # Endpoint not in the resolved set: skip (will be created separately
            # by the extraction pipeline if needed).
            continue
        dedupe_key = "|".join(
            [edge["edge_type"], source["canonical_key"], target["canonical_key"]]
        )
        if dedupe_key in deduped:
            # Keep the higher-confidence edge.
            if edge["confidence_score"] > deduped[dedupe_key]["confidence_score"]:
                deduped[dedupe_key] = edge
            continue
        deduped[dedupe_key] = {
            **edge,
            "source_entity_id": source["canonical_key"],
            "target_entity_id": target["canonical_key"],
        }

    return list(deduped.values())
