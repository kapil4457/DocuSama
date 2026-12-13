"""Tenant-filtered PostgreSQL/pgvector persistence and similarity search."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from uuid import UUID, uuid4

from document_service.database import SessionLocal
from document_service.vector_store.models import VECTOR_DIMENSION, DocumentChunkRecord
from sqlalchemy import or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

logger = logging.getLogger(__name__)


class VectorRepository:
    def __init__(self, expected_dimension: int = VECTOR_DIMENSION) -> None:
        self.expected_dimension = expected_dimension
        if expected_dimension != VECTOR_DIMENSION:
            raise ValueError(
                f"Repository vector dimension is {VECTOR_DIMENSION}; configured provider dimension is {expected_dimension}. "
                "Keep VECTOR_DIMENSION and the embedding model aligned, then apply the matching schema migration."
            )

    def upsert_chunks(
        self,
        *,
        document_id: UUID,
        version_id: UUID,
        organization_id: UUID,
        workspace_id: UUID | None,
        chunks: list,
        embeddings: list[list[float]],
        source_engines: list[str] | None = None,
    ) -> int:
        if len(chunks) != len(embeddings):
            raise ValueError("Number of chunks and embeddings must match")
        if not chunks:
            # Nothing to index — do NOT delete the previous vectors. An empty
            # re-ingestion must never destroy an existing searchable
            # representation; callers treat zero-chunk ingestion as a failure
            # (completion policy) and the version stays as-is.
            return 0
        now = datetime.now(UTC)
        rows = []
        for index, (chunk, embedding) in enumerate(zip(chunks, embeddings, strict=True)):
            if len(embedding) != self.expected_dimension:
                raise ValueError(f"Expected {self.expected_dimension}-dimensional embedding")
            engine = source_engines[index] if source_engines else None
            rows.append({
                "id": uuid4(),
                "chunk_id": chunk.chunk_id,
                "document_id": document_id,
                "version_id": version_id,
                "organization_id": organization_id,
                "workspace_id": workspace_id,
                "chunk_index": index,
                "chunk_type": chunk.chunk_type,
                "content": chunk.text,
                "metadata_json": chunk.metadata,
                "source_engine": engine,
                "embedding": embedding,
                "created_at": now,
                # Backend AuditMixin columns — NOT NULL in the shared table
                # with no server defaults (see vector_store/models.py).
                # createdBy/modifiedBy are filled from the uploader below.
                "createdAt": now,
                "modifiedAt": now,
            })

        from sqlalchemy import delete
        with SessionLocal.begin() as session:
            # Audit actor = the user who registered this version (fall back
            # to the document creator, then the organisation id — the column
            # has no FK, but anything else would fail the ingestion).
            owner_row = session.execute(text("""
                SELECT COALESCE(dv."createdBy", d."createdBy")
                FROM document_versions AS dv
                LEFT JOIN documents AS d ON d.id = dv."documentId"
                WHERE dv."versionId" = :vid
            """), {"vid": str(version_id)}).first()
            uploader = owner_row[0] if owner_row and owner_row[0] else None
            if uploader is None:
                logger.warning(
                    "No createdBy found for version %s; using organization_id as chunk audit actor",
                    version_id,
                )
                uploader = organization_id
            for row in rows:
                row["createdBy"] = uploader
                row["modifiedBy"] = uploader

            # Replace all vectors for this version atomically. This keeps
            # retries/re-ingestion from leaving old chunk rows behind.
            session.execute(delete(DocumentChunkRecord).where(
                DocumentChunkRecord.version_id == version_id,
                DocumentChunkRecord.organization_id == organization_id,
            ))
            if rows:
                statement = pg_insert(DocumentChunkRecord).values(rows)
                # Target the conflict by columns, not constraint name: the table
                # may have been created with a unique index (backend model) or a
                # unique constraint (this model) - ON CONFLICT (cols) works for both.
                statement = statement.on_conflict_do_update(
                    index_elements=["version_id", "chunk_id"],
                    set_={
                        "content": statement.excluded.content,
                        "metadata_json": statement.excluded.metadata_json,
                        "embedding": statement.excluded.embedding,
                        "chunk_type": statement.excluded.chunk_type,
                        "chunk_index": statement.excluded.chunk_index,
                        "organization_id": statement.excluded.organization_id,
                        "workspace_id": statement.excluded.workspace_id,
                        "source_engine": statement.excluded.source_engine,
                        "modifiedAt": statement.excluded.modifiedAt,
                        "modifiedBy": statement.excluded.modifiedBy,
                    },
                )
                session.execute(statement)
        return len(rows)

    def search_similar(
        self,
        *,
        query_embedding: list[float],
        organization_id: UUID,
        workspace_id: UUID | None = None,
        top_k: int = 10,
        document_ids: list[UUID] | None = None,
    ) -> list[dict]:
        """Search only within the caller's organization/workspace boundary."""
        if len(query_embedding) != self.expected_dimension:
            raise ValueError(f"Query embedding must have dimension {self.expected_dimension}")
        if top_k <= 0:
            raise ValueError("top_k must be positive")

        distance = DocumentChunkRecord.embedding.cosine_distance(query_embedding)
        statement = select(DocumentChunkRecord, distance.label("distance")).where(
            DocumentChunkRecord.organization_id == organization_id
        )
        if workspace_id is not None:
            statement = statement.where(
                or_(DocumentChunkRecord.workspace_id.is_(None), DocumentChunkRecord.workspace_id == workspace_id)
            )
        else:
            # No workspace context means organization-level/global documents only;
            # never silently search every workspace in the organization.
            statement = statement.where(DocumentChunkRecord.workspace_id.is_(None))
        if document_ids:
            statement = statement.where(DocumentChunkRecord.document_id.in_(document_ids))
        statement = statement.order_by(distance).limit(top_k)

        with SessionLocal() as session:
            rows = session.execute(statement).all()
            return [
                {
                    "chunk_id": record.chunk_id,
                    "document_id": str(record.document_id),
                    "version_id": str(record.version_id),
                    "content": record.content,
                    "chunk_type": record.chunk_type,
                    "metadata": record.metadata_json,
                    "distance": float(distance_value),
                }
                for record, distance_value in rows
            ]

    def delete_version(self, version_id: UUID, organization_id: UUID) -> int:
        from sqlalchemy import delete
        statement = delete(DocumentChunkRecord).where(
            DocumentChunkRecord.version_id == version_id,
            DocumentChunkRecord.organization_id == organization_id,
        )
        with SessionLocal.begin() as session:
            result = session.execute(statement)
            return int(result.rowcount or 0)
