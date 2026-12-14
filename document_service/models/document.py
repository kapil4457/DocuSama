"""Document and DocumentVersion models."""

import uuid
from datetime import datetime
from enum import Enum

from document_service.models.base import AuditMixin, Base
from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column


class MediaType(str, Enum):
    PDF = "pdf"
    DOCX = "docx"
    TXT = "txt"
    MD = "md"
    PNG = "png"
    HTML = "html"
    CSV = "csv"
    XLSX = "xlsx"
    PPTX = "pptx"


class DocumentScope(str, Enum):
    GLOBAL = "global"
    WORKSPACE = "workspace"


class DocumentVersionStatus(str, Enum):
    PENDING = "pending"
    UPLOADED = "uploaded"
    SECURITY_PENDING = "security_pending"
    SECURITY_RUNNING = "security_running"
    SECURITY_FAILED = "security_failed"
    INGESTING = "ingesting"
    PROCESSING_FAILED = "processing_failed"
    AVAILABLE = "available"
    QUARANTINED = "quarantined"
    ABORTED = "aborted"


class Document(Base, AuditMixin):
    """Document model."""

    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    # NOTE: backend FKs (workspaces.id SET NULL / organizations.id CASCADE)
    # are owned by the backend's tables, which are not in this service's
    # metadata — intentionally not redeclared here (runtime columns match).
    workspaceId: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True
    )
    scope: Mapped[DocumentScope] = mapped_column(
        SAEnum(DocumentScope, name="document_scope", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
    )
    organizationId: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False
    )
    document_name: Mapped[str] = mapped_column(String(500), nullable=False)

    # Relationships disabled - document_service uses separate DB
    # versions: Mapped[list["DocumentVersion"]] = relationship(
    #     "DocumentVersion", back_populates="document", cascade="all, delete-orphan"
    # )

    __table_args__ = (
        Index("ix_documents_organization", "organizationId"),
        Index("ix_documents_workspace", "workspaceId"),
    )


class DocumentVersion(Base, AuditMixin):
    """Document version model."""

    __tablename__ = "document_versions"

    versionId: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    documentId: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[DocumentVersionStatus] = mapped_column(
        SAEnum(DocumentVersionStatus, name="document_version_status", values_callable=lambda e: [m.value for m in e]),
        # Matches the backend default. PENDING = upload in progress (not
        # claimed by this worker); the backend flips it to UPLOADED when
        # the multipart upload finishes.
        default=DocumentVersionStatus.PENDING,
        nullable=False,
    )
    objectKey: Mapped[str | None] = mapped_column(Text, nullable=True)
    storage_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    uploadId: Mapped[str | None] = mapped_column(String(512), nullable=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    fileSize: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    mediaType: Mapped[MediaType] = mapped_column(
        SAEnum(MediaType, name="media_type", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
    )
    workspaceId: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True
    )
    hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True, index=True)
    quarantine_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    retry_count: Mapped[int] = mapped_column(default=0, nullable=False)

    # Security-check tracking (crash recovery + lease fencing: the worker id
    # that owns the claim — status transitions OUT of security_running must
    # present it, so an expired-lease takeover cannot be overwritten by the
    # previous worker).
    security_claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    security_lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    security_worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Earliest time a requeued version may be re-claimed (equal-jitter
    # exponential backoff; NULL = immediately claimable). Mirrors
    # ingestion_next_retry_at so a poison version cannot burn its whole
    # retry budget in one back-to-back burst of download+ClamAV cycles.
    security_next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Ingestion tracking fields
    ingestion_attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    ingestion_worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    ingestion_claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ingestion_lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ingestion_next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ingestion_dead_lettered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ingested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ingestion_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Extraction provenance + usage metrics: engines used, per-call VLM token
    # counts, embedding tokens. Populated by the ingestion worker on success.
    extraction_metrics: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    # Relationships disabled - document_service uses separate DB
    # document: Mapped["Document"] = relationship("Document", back_populates="versions")

    __table_args__ = (
        Index("ix_document_versions_document", "documentId"),
        Index("ix_document_versions_status", "status"),
        Index("ix_document_versions_idempotency", "idempotency_key"),
        Index(
            "ix_document_versions_security_claim",
            "createdAt",
            "versionId",
            postgresql_where=text("status IN ('uploaded', 'security_pending')"),
        ),
        Index(
            "ix_document_versions_ingestion_claim",
            "status",
            "ingestion_next_retry_at",
            "ingestion_lease_expires_at",
            postgresql_where=ingested_at.is_(None),
        ),
        # Backend retrieval indexes (backend document_version.py) — mirrored
        # so a service-bootstrapped DB matches the backend schema.
        Index(
            "ix_document_versions_latest_available",
            "documentId", "status", "createdAt",
        ),
        Index("ix_document_versions_status_created", "status", "createdAt"),
    )