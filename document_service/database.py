"""Database engine and session management for Document Service."""

import logging
from collections.abc import Generator

from document_service.config import get_settings

# Import models so they register with Base.metadata before create_all()
# (DocumentChunkRecord lives in vector_store.models)
from document_service.models import (  # noqa: F401
    Document,
    DocumentScope,
    DocumentVersion,
    DocumentVersionStatus,
    MediaType,
)
from document_service.models.base import Base
from document_service.vector_store.models import DocumentChunkRecord  # noqa: F401
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

logger = logging.getLogger(__name__)

settings = get_settings()

# Create engine with connection pooling
engine = create_engine(
    settings.database_url,
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
    pool_timeout=settings.db_pool_timeout,
    pool_pre_ping=True,
    pool_recycle=1800,
)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
)


def _apply_column_migrations(conn) -> None:
    """Idempotent ALTER TABLEs for columns added to existing deployments.

    create_all() only creates MISSING TABLES; it never adds columns to tables
    that already exist. Every new column added to a model after initial
    deployment must be registered here, guarded by a catalog check so it is
    safe to run on every boot. (A full Alembic setup can replace this later.)
    """
    migrations = [
        # (table, column, DDL)
        ("document_versions", "security_claimed_at",
         'ALTER TABLE document_versions ADD COLUMN "security_claimed_at" TIMESTAMP WITH TIME ZONE'),
        ("document_versions", "security_lease_expires_at",
         'ALTER TABLE document_versions ADD COLUMN "security_lease_expires_at" TIMESTAMP WITH TIME ZONE'),
        ("document_versions", "security_worker_id",
         'ALTER TABLE document_versions ADD COLUMN security_worker_id VARCHAR(128)'),
        ("document_versions", "security_next_retry_at",
         'ALTER TABLE document_versions ADD COLUMN "security_next_retry_at" TIMESTAMP WITH TIME ZONE'),
        ("document_versions", "ingestion_attempt_count",
         'ALTER TABLE document_versions ADD COLUMN ingestion_attempt_count INTEGER DEFAULT 0 NOT NULL'),
        ("document_versions", "ingestion_worker_id",
         'ALTER TABLE document_versions ADD COLUMN ingestion_worker_id VARCHAR(128)'),
        ("document_versions", "ingestion_claimed_at",
         'ALTER TABLE document_versions ADD COLUMN "ingestion_claimed_at" TIMESTAMP WITH TIME ZONE'),
        ("document_versions", "ingestion_lease_expires_at",
         'ALTER TABLE document_versions ADD COLUMN "ingestion_lease_expires_at" TIMESTAMP WITH TIME ZONE'),
        ("document_versions", "ingestion_next_retry_at",
         'ALTER TABLE document_versions ADD COLUMN "ingestion_next_retry_at" TIMESTAMP WITH TIME ZONE'),
        ("document_versions", "ingestion_dead_lettered_at",
         'ALTER TABLE document_versions ADD COLUMN "ingestion_dead_lettered_at" TIMESTAMP WITH TIME ZONE'),
        ("document_versions", "ingested_at",
         'ALTER TABLE document_versions ADD COLUMN "ingested_at" TIMESTAMP WITH TIME ZONE'),
        ("document_versions", "ingestion_error",
         'ALTER TABLE document_versions ADD COLUMN ingestion_error TEXT'),
        ("document_versions", "extraction_metrics",
         'ALTER TABLE document_versions ADD COLUMN extraction_metrics JSONB'),
        ("document_chunks", "source_engine",
         'ALTER TABLE document_chunks ADD COLUMN source_engine VARCHAR(64)'),
        # Backend AuditMixin columns on document_chunks (NOT NULL there).
        # Existing Supabase tables already have them (check skips); legacy
        # service-created tables gain them with defaults for old rows.
        ("document_chunks", "createdAt",
         'ALTER TABLE document_chunks ADD COLUMN "createdAt" TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now()'),
        ("document_chunks", "createdBy",
         'ALTER TABLE document_chunks ADD COLUMN "createdBy" UUID NOT NULL DEFAULT gen_random_uuid()'),
        ("document_chunks", "modifiedAt",
         'ALTER TABLE document_chunks ADD COLUMN "modifiedAt" TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now()'),
        ("document_chunks", "modifiedBy",
         'ALTER TABLE document_chunks ADD COLUMN "modifiedBy" UUID NOT NULL DEFAULT gen_random_uuid()'),
    ]
    existing_tables = {
        row[0]
        for row in conn.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        ).all()
    }
    for table, column, ddl in migrations:
        if table not in existing_tables:
            continue  # fresh DB: create_all() below creates it with all columns
        exists = conn.execute(
            text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name = :table AND column_name = :column"
            ),
            {"table": table, "column": column},
        ).first()
        if not exists:
            conn.execute(text(ddl))
            logger.info("migration applied: %s.%s", table, column)

    # Indexes are never added to existing tables by create_all(), so register
    # the claim-queue indexes here as well (IF NOT EXISTS keeps this safe on
    # every boot). NOTE: no pgvector index is created — HNSW/IVFFlat cap at
    # 2000 dimensions and the production embedding is 4096-dim, so a vector
    # index requires a halfvec/diskann redesign owned by a schema migration.
    index_ddls = [
        "CREATE INDEX IF NOT EXISTS ix_document_versions_security_claim "
        'ON document_versions ("createdAt", "versionId") '
        "WHERE status IN ('uploaded', 'security_pending')",
        "CREATE INDEX IF NOT EXISTS ix_document_versions_ingestion_claim "
        'ON document_versions (status, ingestion_next_retry_at, ingestion_lease_expires_at) '
        "WHERE ingested_at IS NULL",
        # Backend retrieval indexes — mirrored from backend db_engine.py so
        # a service-bootstrapped DB matches the backend schema exactly.
        "CREATE INDEX IF NOT EXISTS ix_document_versions_latest_available "
        'ON document_versions ("documentId", status, "createdAt")',
        "CREATE INDEX IF NOT EXISTS ix_document_versions_status_created "
        'ON document_versions (status, "createdAt")',
    ]
    if "document_versions" in existing_tables:
        for ddl in index_ddls:
            conn.execute(text(ddl))

    chunk_index_ddls = [
        "CREATE INDEX IF NOT EXISTS ix_document_chunks_version_order "
        "ON document_chunks (version_id, chunk_index, chunk_id)",
        "CREATE INDEX IF NOT EXISTS ix_document_chunks_scope_version "
        "ON document_chunks (organization_id, workspace_id, version_id)",
        # Hybrid-search lexical column (generated; backend db_engine.py).
        "ALTER TABLE document_chunks ADD COLUMN IF NOT EXISTS search_tsv tsvector "
        "GENERATED ALWAYS AS (to_tsvector('english', content)) STORED",
        "CREATE INDEX IF NOT EXISTS ix_chunks_search_tsv "
        "ON document_chunks USING GIN (search_tsv)",
    ]
    if "document_chunks" in existing_tables:
        for ddl in chunk_index_ddls:
            conn.execute(text(ddl))


def init_db() -> None:
    # Extensions cannot be declared in models, so this stays here.
    # Everything else (tables, columns, indexes) is defined on the models
    # and created by create_all() — but create_all() does NOT add columns to
    # existing tables, so _apply_column_migrations covers upgrades.
    #
    # A session-level advisory lock serialises concurrent worker boots so two
    # processes cannot race check-then-ALTER migrations (or create_all) and
    # one crash on a duplicate column/table.
    lock_conn = engine.connect()
    try:
        lock_conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": 727272727})
        lock_conn.commit()
        with engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            _apply_column_migrations(conn)
        Base.metadata.create_all(bind=engine)
    finally:
        try:
            lock_conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": 727272727})
            lock_conn.commit()
        except Exception:
            # Never let an unlock failure mask the original migration error.
            logger.exception("Failed to release the init_db advisory lock")
        finally:
            lock_conn.close()
    logger.info("Database initialized successfully")


def get_db() -> Generator[Session, None, None]:
    """Get database session."""
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_db_sync() -> Session:
    """Get a synchronous database session (for background tasks)."""
    return SessionLocal()