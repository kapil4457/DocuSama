"""Configuration for Document Service.

All settings are declared as typed pydantic fields and populated from the
environment / ``.env`` by pydantic-settings (no ``os.getenv`` calls at import
time, so malformed values produce proper validation errors instead of import
crashes). Field names map to upper-case env vars, e.g. ``worker_batch_size``
<-> ``WORKER_BATCH_SIZE``.
"""

import tempfile
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Get the directory where this config.py file is located
CONFIG_DIR = Path(__file__).parent
_DEFAULT_SCAN_DIR = str(Path(tempfile.gettempdir()) / "docusama-scan")


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=CONFIG_DIR / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Database
    database_url: str = Field(
        default="postgresql+psycopg2://postgres@localhost:5433/docusama"
    )

    # Database pool settings (per process; shrink when running many processes)
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_timeout: int = 30

    # Worker settings
    worker_poll_interval: int = 30  # seconds (idle backoff cap; see main loop)
    worker_batch_size: int = 10

    # Security settings (wired into SecurityConfig at startup — see main.py)
    max_file_size: int = 50 * 1024 * 1024  # 50MB
    max_processing_size: int = 50 * 1024 * 1024
    security_max_retries: int = 5
    security_parallel_workers: int = 4
    # Hard cap on one security job's lease renewals; 0 disables the cap.
    security_job_timeout_seconds: int = 1800

    # Chunking guardrails: chunks shorter than this are never embedded or
    # indexed. Ultra-short chunks (figure placeholder captions like
    # "Figure: X reference asset.", table-header fragments, page refs) embed
    # near-identically to each other and cluster at ~0.49 cosine distance to
    # EVERY query — they otherwise crowd real content out of the backend's
    # top-k. Keep this value in sync with the backend's RAG_MIN_CHUNK_CHARS.
    min_chunk_chars: int = 80

    # Tiered OCR: a real local OCR engine (tesseract — free, milliseconds per
    # page) absorbs scanned pages FIRST; the VLM is invoked ONLY as an
    # escalation when OCR output looks poor (handwriting, stamps, complex
    # layouts). Page fallbacks never call the VLM directly.
    # Values: "tesseract" or "auto" enable the local OCR tier (probed at
    # boot); any other value (incl. "none") disables it.
    ocr_provider: str = "tesseract"  # tesseract|auto (anything else disables)
    # Explicit binary path (e.g. Windows: C:\Program Files\Tesseract-OCR\tesseract.exe).
    # Empty = pytesseract's default PATH resolution (probed at boot).
    tesseract_cmd: str = ""
    ocr_escalate_to_vlm: bool = True
    # Escalation thresholds: fewer than min_chars, or less than min_alpha_ratio
    # alphanumeric content, is judged "poor" and escalates to the VLM.
    ocr_min_chars: int = 40
    ocr_min_alpha_ratio: float = 0.55

    # Page classifier thresholds (single source shared with PDFProfiler)
    classifier_min_text_chars: int = 40
    classifier_visual_text_threshold: int = 150
    classifier_picture_threshold: int = 2

    # ClamAV
    clamav_host: str = "127.0.0.1"
    clamav_port: int = 3310
    clamav_timeout: int = 120
    # Directory where scanned files are staged. MUST be the host path of the
    # Docker volume also mounted into the ClamAV container (/shared), because
    # ClamAV's SCAN command operates on paths visible to the daemon.
    # If ClamAV runs natively (not in Docker), set this equal to the system
    # temp dir and CLAMAV_SHARED_MOUNT_CONTAINER to "" (no translation).
    security_scan_dir: str = _DEFAULT_SCAN_DIR
    # Path of that same volume inside the container ("" disables translation).
    clamav_shared_mount_container: str = "/shared"

    # Embedding provider for ingestion indexing. Empty/"none"/"local" uses the
    # local SentenceTransformer (INGESTION_EMBEDDING_MODEL). Remote providers
    # read their credentials from the matching provider's section below.
    embedding_provider: str = ""
    embedding_model: str = "Qwen/Qwen3-Embedding-8B"
    embedding_timeout: float = 120.0
    embedding_parallel_workers: int = 4
    # Optional truncation request; the API may ignore it (see remote_providers).
    # 0 = the model's native dimension.
    embedding_dimensions: int = 0
    # pgvector column size - must match the embedding output dimension above
    # and the document_chunks table DDL.
    vector_dimension: int = 4096
    # Local fallback model (only used when EMBEDDING_PROVIDER is empty/none/local)
    ingestion_embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    ingestion_embedding_device: str = ""

    # Standalone ingestion worker (python -m document_service.ingestion.pipeline)
    ingestion_batch_size: int = 3
    ingestion_poll_interval: int = 10

    # Derived artifacts root. Empty = <service>/derived. The legacy
    # DOCUSAMA_DERIVED_ROOT env var is still honoured by the pipeline.
    derived_root: str = ""
    # Retention window (days) for derived/<version_id>/ directories; the
    # pipeline sweeps expired directories at boot. 0 disables the sweep
    # (artifacts then accumulate forever — not recommended).
    derived_retention_days: int = 7

    # Fallback OCR/Vision provider (VLM) — escalation only, after OCR.
    # Empty or "none" disables VLM escalation; flagged pages whose OCR output
    # is poor are queued as manual-review pending actions.
    fallback_provider: str = ""
    fallback_timeout: float = 120.0
    fallback_max_tokens: int = 2048
    fallback_parallel_workers: int = 4
    # Per-document cap on page-level fallback calls (OCR tier + VLM
    # escalation); overflow pages become manual-review pending actions.
    # Bounded by default: a fully-scanned upload cannot turn into an
    # unbounded per-page VLM bill. 0 = unlimited (not recommended).
    fallback_max_calls_per_document: int = 200
    fallback_max_image_dimension: int = 2000

    # Nebius Token Factory (OpenAI-compatible vision API)
    nebius_api_key: str = Field(default="", repr=False)
    nebius_base_url: str = "https://api.studio.nebius.ai/v1"
    nebius_vision_model: str = "google/gemma-3-27b-it"

    # R2/Object Storage
    r2_account_id: str = Field(default="", repr=False)
    r2_access_key_id: str = Field(default="", repr=False)
    r2_secret_access_key: str = Field(default="", repr=False)
    r2_bucket_name: str = ""
    r2_endpoint: str = ""

    # Logging — applied at startup in main.py
    log_level: str = "INFO"

    # Optional stdlib health/metrics HTTP server port; 0 = disabled.
    health_port: int = 0


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()
