"""add graph rag tables

Revision ID: a7b3c9d1e2f4
Revises: c3a1b2e8d9f4
Create Date: 2026-12-18 12:30:00

Adds graph_entities, graph_edges, and graph_extraction_runs tables for Graph RAG.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.dialects.sqlite import JSON as sqlite_json

# revision identifiers, used by Alembic.
revision = "a7b3c9d1e2f4"
down_revision = "c3a1b2e8d9f4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ---------------- graph_entities ----------------
    op.create_table(
        "graph_entities",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("org_id", sa.Uuid, nullable=False),
        sa.Column("tenant_id", sa.Uuid, nullable=True),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("canonical_key", sa.String(length=256), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("aliases", sqlite_json().with_variant(sa.JSON(), "postgresql"), nullable=False),
        sa.Column("attributes", sqlite_json().with_variant(sa.JSON(), "postgresql"), nullable=False),
        sa.Column(
            "first_source_document_id",
            sa.Uuid,
            sa.ForeignKey("documents.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("source_chunk_ids", sqlite_json().with_variant(sa.JSON(), "postgresql"), nullable=False),
        sa.Column("confidence", sa.String(length=16), nullable=False),
        sa.Column("confidence_score", sa.Float, nullable=False),
        sa.Column("review_status", sa.String(length=16), nullable=False),
        sa.Column(
            "merged_into_id",
            sa.Uuid,
            sa.ForeignKey("graph_entities.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "source_version_id",
            sa.Uuid,
            sa.ForeignKey("document_versions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["orgs.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "org_id", "entity_type", "canonical_key", name="uq_graph_entity_canonical"
        ),
    )
    op.create_index(
        "ix_graph_entities_org", "graph_entities", ["org_id"], unique=False
    )
    op.create_index(
        "ix_graph_entities_type_key",
        "graph_entities",
        ["org_id", "entity_type", "canonical_key"],
        unique=False,
    )

    # ---------------- graph_edges ----------------
    op.create_table(
        "graph_edges",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("org_id", sa.Uuid, nullable=False),
        sa.Column("source_entity_id", sa.Uuid, nullable=False),
        sa.Column("target_entity_id", sa.Uuid, nullable=False),
        sa.Column("edge_type", sa.String(length=64), nullable=False),
        sa.Column("source_document_id", sa.Uuid, nullable=True),
        sa.Column("source_chunk_id", sa.Uuid, nullable=True),
        sa.Column("source_version_id", sa.Uuid, nullable=True),
        sa.Column("extractor", sa.String(length=128), nullable=False),
        sa.Column("confidence", sa.String(length=16), nullable=False),
        sa.Column("confidence_score", sa.Float, nullable=False),
        sa.Column(
            "attributes",
            sqlite_json().with_variant(sa.JSON(), "postgresql"),
            nullable=False,
        ),
        sa.Column("dedupe_key", sa.String(length=512), nullable=False),
        sa.Column("review_status", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["orgs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_entity_id"], ["graph_entities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["target_entity_id"], ["graph_entities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_document_id"], ["documents.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["source_chunk_id"], ["chunks.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["source_version_id"], ["document_versions.id"], ondelete="SET NULL"),
        sa.UniqueConstraint(
            "org_id", "source_entity_id", "target_entity_id", "edge_type", name="uq_graph_edge"
        ),
    )
    op.create_index("ix_graph_edges_org", "graph_edges", ["org_id"], unique=False)
    op.create_index(
        "ix_graph_edges_source", "graph_edges", ["source_entity_id", "edge_type"], unique=False
    )
    op.create_index(
        "ix_graph_edges_target", "graph_edges", ["target_entity_id", "edge_type"], unique=False
    )

    # ---------------- graph_extraction_runs ----------------
    op.create_table(
        "graph_extraction_runs",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("org_id", sa.Uuid, nullable=False),
        sa.Column("document_id", sa.Uuid, nullable=False),
        sa.Column("document_version_id", sa.Uuid, nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("backend", sa.String(length=32), nullable=False),
        sa.Column("entities_created", sa.Integer, nullable=False),
        sa.Column("edges_created", sa.Integer, nullable=False),
        sa.Column("edges_needing_review", sa.Integer, nullable=False),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["org_id"], ["orgs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["document_version_id"], ["document_versions.id"], ondelete="SET NULL"
        ),
    )
    op.create_index(
        "ix_graph_extraction_runs_org", "graph_extraction_runs", ["org_id"], unique=False
    )
    op.create_index(
        "ix_graph_extraction_runs_document",
        "graph_extraction_runs",
        ["document_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("graph_extraction_runs")
    op.drop_table("graph_edges")
    op.drop_table("graph_entities")
