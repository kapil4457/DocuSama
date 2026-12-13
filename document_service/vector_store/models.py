"""SQLAlchemy model for tenant-scoped document chunks and vectors."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

# Must match the embedding provider's output dimension (EMBEDDING_DIMENSIONS,
# or its native size when unset). Qwen3-Embedding-8B via Nebius = 4096.
# Sourced from Settings (single config source) rather than a second env read.
from document_service.config import get_settings as _get_settings
from document_service.models.base import Base

# Ensure referenced tables are registered on the shared declarative metadata.
from document_service.models.document import Document, DocumentVersion  # noqa: F401
from pgvector.sqlalchemy import Vector
from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

VECTOR_DIMENSION = int(_get_settings().vector_dimension)


class DocumentChunkRecord(Base):
    __tablename__ = "document_chunks"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    chunk_id: Mapped[str] = mapped_column(String(64), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_versions.versionId", ondelete="CASCADE"), nullable=False
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_type: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # Engine that produced this chunk's text: "docling", "nebius_vlm",
    # "text_parser", etc. Nullable because it's only set at upsert time.
    source_engine: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embedding: Mapped[list[float]] = mapped_column(Vector(VECTOR_DIMENSION), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )
    # Backend AuditMixin columns (backend/database/models/base_model.py):
    # the shared Supabase table has these NOT NULL with no server defaults,
    # so the worker must supply them on every INSERT or Postgres rejects
    # the row ("null value in column createdAt violates not-null constraint").
    createdAt: Mapped[datetime] = mapped_column(
        "createdAt", DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )
    createdBy: Mapped[uuid.UUID] = mapped_column(
        "createdBy", UUID(as_uuid=True), nullable=False
    )
    modifiedAt: Mapped[datetime] = mapped_column(
        "modifiedAt", DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC), nullable=False,
    )
    modifiedBy: Mapped[uuid.UUID] = mapped_column(
        "modifiedBy", UUID(as_uuid=True), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("version_id", "chunk_id", name="uq_document_chunks_version_chunk"),
        Index("ix_document_chunks_tenant", "organization_id", "workspace_id"),
        Index("ix_document_chunks_document_version", "document_id", "version_id"),
        # Backend retrieval indexes (backend document_chunk.py) — mirrored.
        Index("ix_document_chunks_version_order", "version_id", "chunk_index", "chunk_id"),
        Index(
            "ix_document_chunks_scope_version",
            "organization_id", "workspace_id", "version_id",
        ),
    )
