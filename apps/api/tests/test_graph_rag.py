"""Tests for Graph RAG: extraction pipeline, entity resolution, and graph store."""

from __future__ import annotations

import uuid

import pytest

from app.services.graph.extraction import (
    LlmExtractionResult,
    _resolve_entities,
    extract_structured,
    extract_with_llm,
    merge_entities,
    normalize_key,
    run_extraction,
    suggest_resolution,
)
from app.services.graph.models import (
    CONFIDENCE_HIGH,
    CONFIDENCE_LOW,
    CONFIDENCE_MEDIUM,
    EDGE_TYPES,
    ENTITY_TYPES,
    REVIEW_APPROVED,
    REVIEW_PENDING,
    REVIEW_REJECTED,
    confidence_rank,
)
from app.services.graph.store import (
    GraphNeighborhood,
    NullGraphStore,
    get_graph_store_safe,
)


class TestStructuredExtraction:
    """Test structured source extraction (YAML/manifests/CMDB)."""

    def test_extract_k8s_manifest(self):
        text = """---
kind: Service
metadata:
  name: api-gateway
spec:
  image: registry.example.com/api-gateway:1.2.3
---
kind: Deployment
metadata:
  name: api-backend
spec:
  image: registry.example.com/api-backend:2.0.0
  depends_on: [api-gateway]
"""
        result = extract_structured(text, str(uuid.uuid4()))
        entity_types = {(e["entity_type"], e["canonical_key"]) for e in result.entities}

        # Both manifests should produce Service entities.
        assert ("Service", "api-gateway") in entity_types
        assert ("Service", "api-backend") in entity_types

        # Dependency edges should be detected.
        edge_types = {e["edge_type"] for e in result.edges}
        assert "DEPENDS_ON" in edge_types

    def test_extract_ownership(self):
        text = """
owner: alice@example.com
team: platform
"""
        result = extract_structured(text, str(uuid.uuid4()))
        person_keys = {
            (e["entity_type"], e["canonical_key"]) for e in result.entities
        }
        assert ("Person", "alice-example-com") in person_keys
        assert ("Team", "platform") in person_keys

        edge_types = {e["edge_type"] for e in result.edges}
        assert "AUTHORED_BY" in edge_types
        assert "OWNS" in edge_types

    def test_empty_text(self):
        result = extract_structured("", str(uuid.uuid4()))
        assert result.entities == []
        assert result.edges == []

    def test_no_manifest(self):
        result = extract_structured("just some prose text", str(uuid.uuid4()))
        # Structured extraction should not produce entities from prose.
        assert result.entities == []


class TestEntityResolution:
    """Test entity resolution: canonical keys, aliases, merges."""

    def test_normalize_key(self):
        assert normalize_key("API Gateway") == "api-gateway"
        assert normalize_key("  api_gateway  ") == "api-gateway"
        assert normalize_key("service.api.v1") == "service.api.v1"

    def test_merge_entities(self):
        canonical = {
            "entity_type": "Service",
            "canonical_key": "api",
            "name": "API",
            "aliases": ["api"],
            "attributes": {"version": "1.0"},
            "confidence": CONFIDENCE_MEDIUM,
            "confidence_score": 0.7,
        }
        duplicate = {
            "entity_type": "Service",
            "canonical_key": "api",
            "name": "API Gateway",
            "aliases": ["API Gateway", "api-gateway"],
            "attributes": {"team": "platform"},
            "confidence": CONFIDENCE_HIGH,
            "confidence_score": 0.95,
        }
        merged = merge_entities(canonical, duplicate)
        assert merged["confidence"] == CONFIDENCE_HIGH
        assert "api-gateway" in merged["aliases"]
        assert merged["attributes"]["team"] == "platform"

    def test_suggest_resolution_exact_key(self):
        existing = {
            "entity_type": "Service",
            "canonical_key": "api-gateway",
            "name": "API Gateway",
            "aliases": ["api-gateway"],
        }
        new = {
            "entity_type": "Service",
            "canonical_key": "api-gateway",
            "name": "API Gateway",
        }
        candidate = suggest_resolution(new, [existing])
        assert candidate is not None
        assert candidate.score == 1.0
        assert candidate.reason == "canonical_key_match"

    def test_suggest_resolution_alias_overlap(self):
        existing = {
            "entity_type": "Service",
            "canonical_key": "api",
            "name": "API",
            "aliases": ["api-gateway"],
        }
        new = {
            "entity_type": "Service",
            "canonical_key": "api-gateway",
            "name": "API Gateway",
        }
        candidate = suggest_resolution(new, [existing])
        assert candidate is not None
        assert candidate.score >= 0.82

    def test_suggest_resolution_no_match(self):
        existing = {
            "entity_type": "Service",
            "canonical_key": "billing",
            "name": "Billing",
        }
        new = {
            "entity_type": "Service",
            "canonical_key": "auth",
            "name": "Auth",
        }
        candidate = suggest_resolution(new, [existing])
        # Below threshold.
        assert candidate is None or candidate.score < 0.82

    def test_resolve_entities_merges_duplicates(self):
        entities = [
            {
                "entity_type": "Service",
                "canonical_key": "api",
                "name": "API",
                "aliases": ["api"],
                "attributes": {},
                "confidence": CONFIDENCE_MEDIUM,
                "confidence_score": 0.7,
            },
            {
                "entity_type": "Service",
                "canonical_key": "api",
                "name": "API Gateway",
                "aliases": ["api-gateway"],
                "attributes": {},
                "confidence": CONFIDENCE_HIGH,
                "confidence_score": 0.95,
            },
        ]
        resolved = _resolve_entities(entities)
        assert len(resolved) == 1
        assert resolved[0]["confidence"] == CONFIDENCE_HIGH


class TestLlmExtraction:
    """Test LLM extraction payload validation and fallback."""

    def test_validate_payload_valid(self):
        from app.services.graph.extraction import _validate_extraction_payload

        payload = {
            "entities": [
                {
                    "entity_type": "Service",
                    "canonical_key": "api",
                    "name": "API",
                    "aliases": ["api-gateway"],
                    "confidence": CONFIDENCE_HIGH,
                    "confidence_score": 0.95,
                }
            ],
            "edges": [
                {
                    "source_entity_id": "api",
                    "source_type": "Service",
                    "target_entity_id": "db",
                    "target_type": "Service",
                    "edge_type": "DEPENDS_ON",
                    "confidence": CONFIDENCE_MEDIUM,
                    "confidence_score": 0.8,
                }
            ],
        }
        entities, edges, warnings = _validate_extraction_payload(
            payload,
            document_id=str(uuid.uuid4()),
        )
        assert len(entities) == 1
        assert len(edges) == 1
        assert warnings == []

    def test_validate_payload_invalid_entity_type(self):
        from app.services.graph.extraction import _validate_extraction_payload

        payload = {
            "entities": [
                {
                    "entity_type": "InvalidType",
                    "canonical_key": "x",
                    "name": "X",
                    "confidence": CONFIDENCE_MEDIUM,
                    "confidence_score": 0.5,
                }
            ],
            "edges": [],
        }
        entities, edges, warnings = _validate_extraction_payload(
            payload,
            document_id=str(uuid.uuid4()),
        )
        assert entities == []
        assert len(warnings) == 1

    def test_validate_payload_invalid_edge_type(self):
        from app.services.graph.extraction import _validate_extraction_payload

        payload = {
            "entities": [],
            "edges": [
                {
                    "source_entity_id": "a",
                    "source_type": "Service",
                    "target_entity_id": "b",
                    "target_type": "Service",
                    "edge_type": "INVALID_EDGE",
                    "confidence": CONFIDENCE_MEDIUM,
                    "confidence_score": 0.5,
                }
            ],
        }
        entities, edges, warnings = _validate_extraction_payload(
            payload,
            document_id=str(uuid.uuid4()),
        )
        assert edges == []
        assert len(warnings) == 1

    def test_fallback_when_no_llm(self):
        # When no provider/model is configured, extract_with_llm should fall
        # back to structured extraction.
        import asyncio

        text = "kind: Service\nmetadata:\n  name: test-service"
        result = asyncio.run(
            extract_with_llm(
                text,
                document_id=str(uuid.uuid4()),
                document_name="test.yaml",
            )
        )
        # With no provider configured, it falls back to structured extraction.
        assert isinstance(result, LlmExtractionResult)
        # structured extraction should find the Service entity
        assert any(e["entity_type"] == "Service" for e in result.entities)


class TestGraphModels:
    """Test graph model constants and helper functions."""

    def test_entity_types(self):
        assert "Project" in ENTITY_TYPES
        assert "Service" in ENTITY_TYPES
        assert "Document" in ENTITY_TYPES

    def test_edge_types(self):
        assert "OWNS" in EDGE_TYPES
        assert "DEPENDS_ON" in EDGE_TYPES
        assert "AFFECTS" in EDGE_TYPES

    def test_confidence_rank(self):
        assert confidence_rank[CONFIDENCE_HIGH] > confidence_rank[CONFIDENCE_MEDIUM]
        assert confidence_rank[CONFIDENCE_MEDIUM] > confidence_rank[CONFIDENCE_LOW]

    def test_review_statuses(self):
        assert REVIEW_PENDING == "pending"
        assert REVIEW_APPROVED == "approved"
        assert REVIEW_REJECTED == "rejected"


class TestGraphStoreFactory:
    """Test graph store factory and null store."""

    @pytest.mark.asyncio
    async def test_null_store_is_safe(self):
        store = await get_graph_store_safe("org-1")
        # TELVYN_GRAPH_BACKEND defaults to "none" in the test env
        assert store.name == "none"
        result = await store.search_entities("org-1", "api")
        assert result == []

    @pytest.mark.asyncio
    async def test_get_graph_store_safe_never_raises(self):
        # Even with invalid config, get_graph_store_safe should return NullGraphStore.
        import os

        # Temporarily set an invalid backend
        old = os.environ.get("TELVYN_GRAPH_BACKEND")
        os.environ["TELVYN_GRAPH_BACKEND"] = "invalid-backend"
        try:
            store = await get_graph_store_safe("org-1")
            # Should return null store rather than raising
            assert store.name == "none"
        finally:
            if old is None:
                os.environ.pop("TELVYN_GRAPH_BACKEND", None)
            else:
                os.environ["TELVYN_GRAPH_BACKEND"] = old

    @pytest.mark.asyncio
    async def test_null_store_neighborhood(self):
        store = NullGraphStore()
        result = await store.get_neighborhood("org-1", ["id-1"], max_depth=2)
        assert isinstance(result, GraphNeighborhood)
        assert result.nodes == []
        assert result.edges == []


class TestRunExtraction:
    """Test the extraction orchestrator with graph disabled."""

    @pytest.mark.asyncio
    async def test_run_extraction_disabled(self):
        # With graph backend=none, run_extraction should return early with an
        # error summary but still succeed (no crash).
        summary = await run_extraction(
            str(uuid.uuid4()),
            org_id="org-1",
            text="kind: Service\nmetadata:\n  name: test",
            document_name="test.yaml",
        )
        assert summary.run_id
        assert summary.document_id
        # Graph disabled -> entities/edges are 0 and error mentions disabled.
        assert summary.entities_created == 0
        assert summary.edges_created == 0
        assert "disabled" in (summary.error or "").lower()
