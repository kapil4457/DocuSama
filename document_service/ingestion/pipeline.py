"""End-to-end document ingestion orchestration for DocuSama."""

from __future__ import annotations

import json
import logging
import os
import random
import re
import shutil
import socket
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC
from pathlib import Path
from typing import Any

from document_service.chunking.structural import StructuralChunker
from document_service.chunking.tabular import TabularChunker
from document_service.embeddings.embedding_manager import EmbeddingManager
from document_service.ingestion.state_manager import IngestionJob, IngestionStateManager
from document_service.intelligence.canonical.document import CanonicalDocument
from document_service.intelligence.canonical.elements import CanonicalElement, ElementType
from document_service.intelligence.canonical.page import CanonicalPage
from document_service.intelligence.classification.page_classifier import (
    DocumentClassification,
    PageClassifier,
)
from document_service.intelligence.extraction.base import DocumentExtractionError
from document_service.intelligence.extraction.docling_parser import DoclingParser
from document_service.intelligence.extraction.image_processor import ImageProcessingResult, ImageProcessor
from document_service.intelligence.profiling.document_profiler import DocumentProfiler
from document_service.intelligence.profiling.pdf_profiler import PDFProfiler
from document_service.intelligence.routing.extraction_router import ExtractionRouter, ExtractionRoutingResult
from document_service.preprocessing.normalizer import TextNormalizer
from document_service.preprocessing.pii_detector import PIIDetector
from document_service.preprocessing.quality_checker import (
    ExtractionQualityChecker,
    QualityIssue,
)
from document_service.preprocessing.secrets_scanner import SecretsScanner
from document_service.vector_store.repository import VectorRepository

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class IngestionResult:
    document_id: str
    version_id: str | None
    source_name: str
    artifact_directory: str
    canonical_document: CanonicalDocument
    document_profile: dict[str, Any]
    pdf_profile: dict[str, Any] | None
    classification: dict[str, Any]
    routing: dict[str, Any]
    quality_report: dict[str, Any]
    pii_report: dict[str, Any]
    secrets_report: dict[str, Any]
    chunks_created: int
    chunks_indexed: int
    extraction_metrics: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "version_id": self.version_id,
            "source_name": self.source_name,
            "artifact_directory": self.artifact_directory,
            "document_profile": self.document_profile,
            "pdf_profile": self.pdf_profile,
            "classification": self.classification,
            "routing": self.routing,
            "quality_report": self.quality_report,
            "pii_report": self.pii_report,
            "secrets_report": self.secrets_report,
            "chunks_created": self.chunks_created,
            "chunks_indexed": self.chunks_indexed,
            "warnings": self.warnings,
        }


def _sweep_derived_artifacts(root: Path, retention_days: int) -> None:
    """Delete ``derived/<version_id>/`` directories older than the retention
    window. Without this the artifact root grows forever (page PNGs per
    version, retries included). In-flight versions always have fresh
    directory mtimes, so a running ingestion is never swept out from
    under a worker."""
    if retention_days <= 0:
        return
    cutoff = time.time() - retention_days * 86400
    try:
        entries = list(root.iterdir())
    except OSError:
        return
    for entry in entries:
        try:
            if entry.is_dir() and entry.stat().st_mtime < cutoff:
                shutil.rmtree(entry, ignore_errors=True)
                logger.info("Removed expired derived artifacts: %s", entry)
        except OSError:
            continue


class IngestionPipeline:
    """Run extraction → profiling → routing → canonicalization → indexing."""

    def __init__(
        self,
        *,
        parser: DoclingParser | None = None,
        image_processor: ImageProcessor | None = None,
        document_profiler: DocumentProfiler | None = None,
        pdf_profiler: PDFProfiler | None = None,
        classifier: PageClassifier | None = None,
        router: ExtractionRouter | None = None,
        normalizer: TextNormalizer | None = None,
        quality_checker: ExtractionQualityChecker | None = None,
        pii_detector: PIIDetector | None = None,
        secrets_scanner: SecretsScanner | None = None,
        structural_chunker: StructuralChunker | None = None,
        tabular_chunker: TabularChunker | None = None,
        embedding_manager: EmbeddingManager | None = None,
        vector_repository: VectorRepository | None = None,
        state_manager: IngestionStateManager | None = None,
        artifact_root: Path | str | None = None,
    ) -> None:
        from document_service.config import get_settings

        _settings = get_settings()
        self.parser = parser or DoclingParser(
            max_file_size=int(_settings.max_processing_size or 0) or None
        )
        self.image_processor = image_processor or ImageProcessor()
        self.document_profiler = document_profiler or DocumentProfiler()
        self.pdf_profiler = pdf_profiler or PDFProfiler(
            min_text_chars=int(_settings.classifier_min_text_chars)
        )
        self.classifier = classifier or PageClassifier(
            min_text_chars=int(_settings.classifier_min_text_chars),
            visual_text_threshold=int(_settings.classifier_visual_text_threshold),
            picture_threshold=int(_settings.classifier_picture_threshold),
        )
        self.router = router or ExtractionRouter()
        self.normalizer = normalizer or TextNormalizer()
        self.quality_checker = quality_checker or ExtractionQualityChecker()
        self.pii_detector = pii_detector or PIIDetector()
        self.secrets_scanner = secrets_scanner or SecretsScanner()
        # Single traversal: the structural chunker owns table chunking inline
        # (delegating to the tabular chunker) so chunk order == reading order.
        # min_chunk_chars is passed down so a short lead-in paragraph directly
        # before a table merges into the table chunk instead of being emitted
        # (and then dropped) as an ultra-short standalone chunk.
        self.structural_chunker = structural_chunker or StructuralChunker(
            tabular_chunker=tabular_chunker,
            min_chunk_chars=max(0, int(_settings.min_chunk_chars)),
        )
        self.tabular_chunker = self.structural_chunker.tabular
        self.embedding_manager = embedding_manager
        self.vector_repository = vector_repository
        self.state_manager = state_manager or IngestionStateManager()
        self.artifact_root = Path(
            artifact_root
            or os.getenv("DOCUSAMA_DERIVED_ROOT")
            or _settings.derived_root
            or str(Path(__file__).resolve().parents[1] / "derived")
        )
        # Retention sweep at boot: expired derived/<version>/ dirs are
        # removed so the artifact root cannot grow without bound.
        _sweep_derived_artifacts(self.artifact_root, int(getattr(_settings, "derived_retention_days", 0) or 0))

        if (self.embedding_manager is None) != (self.vector_repository is None):
            raise ValueError(
                "Provide both embedding_manager and vector_repository, or neither."
            )
        # NOTE: no per-document mutable state lives on the instance (vision
        # records / embedding deltas are locals in process_file), so a
        # pipeline instance's process_file is safe to run concurrently
        # across documents in separate processes.

    def process_file(
        self,
        source_path: Path | str,
        *,
        document_id: str | uuid.UUID,
        version_id: str | uuid.UUID | None = None,
        organization_id: str | uuid.UUID | None = None,
        workspace_id: str | uuid.UUID | None = None,
        display_name: str | None = None,
        abort_event: threading.Event | None = None,
    ) -> IngestionResult:
        """Process one security-approved local file."""
        path = Path(source_path)
        version_text = str(version_id) if version_id else None
        document_text = str(document_id)

        # Fail fast on permanent/config errors BEFORE any paid parse/VLM/
        # embedding work (these previously burned a full pipeline run).
        if self.embedding_manager is not None and self.vector_repository is not None and organization_id is None:
            raise ValueError("organization_id is required for tenant-safe vector indexing")
        from document_service.config import get_settings as _get_settings

        _max_processing = int(_get_settings().max_processing_size or 0)
        if _max_processing > 0 and path.is_file() and path.stat().st_size > _max_processing:
            raise ValueError(
                f"Input file exceeds maximum processing size ({path.stat().st_size} > {_max_processing} bytes)"
            )

        _segment = re.sub(r"[^A-Za-z0-9._-]", "_", version_text or uuid.uuid4().hex)
        if _segment in ("", ".", ".."):
            _segment = uuid.uuid4().hex
        artifact_dir = self.artifact_root / _segment
        artifact_dir.mkdir(parents=True, exist_ok=True)
        # Drop stale exported images from a previous attempt of this version
        # (a retry that yields fewer pages must not leave orphan page_*.png).
        _stale_images = artifact_dir / "images"
        if _stale_images.is_dir():
            shutil.rmtree(_stale_images, ignore_errors=True)

        vision_records: list = []

        if path.suffix.lower() == ".txt":
            # Standalone TXT is not listed as a native Docling input format;
            # use the simple reader and map its blocks directly to canonical elements.
            text_result = self.router.text_parser.parse(path)
            canonical = self._canonical_from_text(
                text_result, path, document_text, version_text, display_name
            )
            profile = {
                "file_name": display_name or path.name,
                "file_extension": ".txt",
                "parser_name": "text_parser",
                "encoding": text_result.encoding,
                "total_elements": len(text_result.blocks),
                "total_text_chars": len(text_result.full_text),
                "total_words": len(text_result.full_text.split()),
                "total_tables": 0,
                "total_pictures": 0,
                "locations": [],
            }
            pdf_profile = None
            classification = DocumentClassification(
                file_name=display_name or path.name,
                media_type="text/plain",
                total_pages=0,
                classifications=[],
                requires_fallback=False,
                page_level_classification_available=False,
                notes=["Plain text was parsed directly; no page-level visual classification is required."],
            )
            images = ImageProcessingResult(output_directory=str((artifact_dir / "images").resolve()))
            routing = ExtractionRoutingResult(
                file_extension=".txt",
                warnings=[],
            )
            parser_name = "text_parser"
        else:
            extraction = self.parser.parse(path)
            profile = self.document_profiler.profile(
                extraction.document,
                source_path=path,
                parser_name=extraction.parser_name,
            )
            if display_name:
                profile.file_name = display_name
            pdf_profile = self.pdf_profiler.profile(extraction.document) if path.suffix.lower() == ".pdf" else None
            images = self.image_processor.process(
                extraction.document,
                artifact_dir / "images",
                source_path=path,
            )
            classification = self.classifier.classify(
                profile,
                pdf_profile,
                image_result=images,
            )
            # Attribute THIS document's vision calls via an explicit provider
            # reference + call-count snapshot (tiered OCR escalations record
            # on the same provider). Records are locals — no instance state.
            _vision_provider = self._vision_provider()
            _vision_before = self._vision_call_count(_vision_provider)
            routing = self.router.route(
                source_path=path,
                classification=classification,
                image_result=images,
                docling_document=extraction.document,
            )
            vision_records = self._drain_vision_calls_from(_vision_provider, _vision_before)
            canonical = CanonicalDocument.from_docling(
                extraction.document,
                source_path=path,
                parser_name=extraction.parser_name,
                version_id=version_text,
                image_result=images,
            )
            parser_name = extraction.parser_name
            canonical.warnings.extend(extraction.warnings)

        canonical.document_id = document_text
        canonical.version_id = version_text
        canonical.file_name = display_name or path.name
        # Image paths that actually recorded a successful VLM call for THIS
        # document: tiered fallback outputs from other paths were produced by
        # the local OCR tier (provenance fix — good OCR was previously
        # mislabelled as VLM output).
        vlm_ok_paths = {
            str(record.image_path)
            for record in vision_records
            if getattr(record, "status", None) == "ok"
        }
        self._merge_fallback_content(canonical, routing, vlm_ok_paths)
        profile_data = profile.to_dict() if hasattr(profile, "to_dict") else profile
        extraction_metrics = self._build_extraction_metrics(routing, parser_name, vision_records)
        canonical.metadata.update({
            "document_profile": profile_data,
            "classification": classification.to_dict(),
            "routing": routing.to_dict(),
            "extraction_metrics": extraction_metrics,
            "source_document_id": document_text,
            "source_version_id": version_text,
            "parser_name": parser_name,
            "organization_id": str(organization_id) if organization_id else None,
            "workspace_id": str(workspace_id) if workspace_id else None,
        })
        canonical.warnings.extend(images.warnings)
        canonical.warnings.extend(routing.warnings)

        self.normalizer.normalize_document(canonical)
        pii_report = self.pii_detector.scan_document(canonical, redact=True)
        secrets_report = self.secrets_scanner.scan_document(canonical, redact=True)
        quality_report = self.quality_checker.check(canonical)

        # Single traversal: tables are chunked inline at their document
        # position by the structural chunker (delegating to the tabular
        # chunker), so chunk order == reading order.
        chunks = self.structural_chunker.chunk_document(canonical)
        # Noise floor: never embed or index ultra-short chunks. Chunks that
        # short cannot carry an answer, and near-identical short fragments
        # (figure placeholder captions, header rows) embed almost identically
        # to each other, so they rank above real content for every query.
        from document_service.config import get_settings
        min_chunk_chars = max(0, int(get_settings().min_chunk_chars))
        dropped_short = 0
        if min_chunk_chars > 0:
            kept = [c for c in chunks if len(c.text) >= min_chunk_chars]
            dropped_short = len(chunks) - len(kept)
            if dropped_short:
                logger.info(
                    "Dropped %d chunk(s) shorter than %d chars for %s",
                    dropped_short, min_chunk_chars, canonical.file_name,
                )
            chunks = kept
            extraction_metrics["chunks_dropped_below_min_chars"] = dropped_short
        # Per-chunk provenance: which engine produced each chunk's text.
        # Fallback chunks carry their engine in metadata (set by
        # _merge_fallback_content); everything else came from the primary parser.
        source_engines: list[str] = []
        for chunk in chunks:
            chunk.metadata.update({
                "document_id": document_text,
                "version_id": version_text,
                "organization_id": str(organization_id) if organization_id else None,
                "workspace_id": str(workspace_id) if workspace_id else None,
                "source_file": canonical.file_name,
            })
            extraction_meta = chunk.metadata.get("extraction")
            if extraction_meta is None:
                extraction_meta = {"engine": parser_name}
                chunk.metadata["extraction"] = extraction_meta
            source_engines.append(str(extraction_meta.get("engine", parser_name)))

        indexed_count = 0
        embedding_delta: dict[str, int] = {}
        if self.embedding_manager and self.vector_repository:
            # (organization_id presence was checked before any paid work.)
            # Lease-lost guard in front of the paid stages: once another
            # worker owns the claim, this attempt's results would be fenced
            # out at mark_completed anyway — do not pay for them.
            self._abort_if_lease_lost(abort_event, "embedding")
            # Embedding usage: snapshot immediately around embed_chunks so the
            # delta reflects exactly THIS document's embedding calls.
            embed_before = self._embedding_usage_snapshot()
            embeddings = self.embedding_manager.embed_chunks(chunks)
            embed_after = self._embedding_usage_snapshot()
            embedding_delta = {
                key: embed_after.get(key, 0) - embed_before.get(key, 0)
                for key in embed_after
            }
            self._abort_if_lease_lost(abort_event, "vector upsert")
            indexed_count = self.vector_repository.upsert_chunks(
                document_id=uuid.UUID(document_text),
                version_id=uuid.UUID(version_text) if version_text else self._missing_version_id(),
                organization_id=uuid.UUID(str(organization_id)),
                workspace_id=uuid.UUID(str(workspace_id)) if workspace_id else None,
                chunks=chunks,
                embeddings=embeddings,
                source_engines=source_engines,
            )

        # Embedding usage metrics — PER-DOCUMENT DELTA: the provider is
        # long-lived across batch jobs, so use the before/after snapshot
        # taken around THIS document, not cumulative counters. Totals are
        # ASSIGNED the delta (the old setdefault kept 0 / the previous
        # document's figure). AI credits are deliberately NOT ledgered here:
        # run_worker_once ledgers only after mark_completed succeeds, so
        # retries and lost-lease attempts are never double-charged.
        provider = getattr(self.embedding_manager, "provider", None)
        if provider is not None and hasattr(provider, "total_prompt_tokens"):
            delta = embedding_delta or {}
            extraction_metrics["engines"].append({
                "engine": "remote_embeddings",
                "provider": type(provider).__name__,
                "provider_name": getattr(provider, "provider_name", None) or "unknown",
                "model": getattr(provider, "model", None),
                "requests": delta.get("embedding_requests", 0),
                "prompt_tokens": delta.get("embedding_prompt_tokens", 0),
                "chunks_embedded": len(chunks),
            })
            extraction_metrics["totals"]["embedding_prompt_tokens"] = delta.get("embedding_prompt_tokens", 0)
            extraction_metrics["totals"]["embedding_requests"] = delta.get("embedding_requests", 0)

        # Zero-chunk guard: an image-only document with no VLM fallback
        # configured produces no searchable content at all. Do not fail the
        # version (the file is still stored), but record the error loudly in
        # both the quality report and the summary so the operator can
        # re-ingest after configuring fallbacks.
        if not chunks:
            quality_report.issues.append(QualityIssue(
                "no_chunks_indexed", "error",
                "No chunks were produced; document is not searchable. "
                "Check extraction metrics and fallback provider configuration.",
            ))
        extraction_metrics.setdefault("totals", {})
        extraction_metrics["totals"]["chunks_created"] = len(chunks)
        extraction_metrics["totals"]["chunks_indexed"] = indexed_count
        extraction_metrics["totals"]["pending_actions"] = len(routing.pending_actions)

        # Persist canonical output and processing reports as a local derived artifact.
        canonical_doc = canonical.to_dict()
        # Redaction invariant: the summary must serialise the ALREADY-REDACTED
        # copies the scanners walked (canonical.metadata holds the deep
        # copies mutated in place). Re-serialising the live routing/
        # classification objects here would bypass redaction entirely and
        # leak raw fallback text into ingestion_summary.json + its R2 mirror
        # (the DS-003 leak class, relocated).
        ingestion_summary = self._ingestion_summary(
            canonical,
            pdf_profile.to_dict() if pdf_profile else None,
            quality_report,
            pii_report,
            secrets_report,
            extraction_metrics,
            indexed_count,
        )
        # Serialise ONCE: the same bytes go to local disk and to R2.
        canonical_bytes = json.dumps(canonical_doc, ensure_ascii=False, indent=2, default=str).encode("utf-8")
        summary_bytes = json.dumps(ingestion_summary, ensure_ascii=False, indent=2, default=str).encode("utf-8")
        self._write_bytes(artifact_dir / "canonical_document.json", canonical_bytes)
        self._write_bytes(artifact_dir / "ingestion_summary.json", summary_bytes)

        # Mirror derived artifacts into R2 under version-specific keys so
        # ephemeral/multi-container workers don't strand reports on one
        # machine. Best-effort: local copies remain the fallback.
        self._upload_derived_artifacts(
            version_text or (document_text or ""),
            {
                "canonical_document.json": canonical_bytes,
                "ingestion_summary.json": summary_bytes,
            },
        )

        # Persist the router's pending_actions into the shared review queue
        # so operators can actually resolve them (best-effort).
        from document_service.models.review import persist_pending_actions
        persist_pending_actions(
            organization_id=organization_id,
            document_id=document_text,
            version_id=version_text or document_text,
            pending_actions=routing.pending_actions,
        )

        return IngestionResult(
            document_id=document_text,
            version_id=version_text,
            source_name=canonical.file_name,
            artifact_directory=str(artifact_dir.resolve()),
            canonical_document=canonical,
            document_profile=profile_data,
            pdf_profile=pdf_profile.to_dict() if pdf_profile else None,
            classification=classification.to_dict(),
            routing=routing.to_dict(),
            quality_report=quality_report.to_dict(),
            pii_report=pii_report.to_dict(),
            secrets_report=secrets_report.to_dict(),
            chunks_created=len(chunks),
            chunks_indexed=indexed_count,
            extraction_metrics=extraction_metrics,
            warnings=canonical.warnings.copy(),
        )

    def run_worker_once(self, worker_id: str, batch_size: int = 3) -> int:
        """Claim and process one batch of security-approved versions from R2."""
        from document_service.utils.object_storage import get_object

        if self.embedding_manager is None or self.vector_repository is None:
            raise RuntimeError(
                "Background ingestion requires both an embedding_manager and vector_repository; "
                "refusing to mark extracted-but-unindexed documents as completed."
            )

        jobs = self.state_manager.claim_batch(worker_id, batch_size)
        completed = 0
        for job in jobs:
            try:
                with tempfile.TemporaryDirectory(prefix="docusama-ingest-") as temp_dir:
                    suffix = f".{job.media_type.lower().lstrip('.')}"
                    local_path = Path(temp_dir) / f"source{suffix}"
                    from document_service.utils.object_storage import object_exists

                    if object_exists(job.storage_path) is False:
                        # Definite absence — permanent (see _is_permanent_error).
                        raise ValueError(f"Object not found in storage: {job.storage_path}")
                    if not get_object(job.storage_path, str(local_path)):
                        raise RuntimeError(f"Could not download object {job.storage_path}")

                    with self._lease_heartbeat(job, worker_id) as lease_lost:
                        result = self.process_file(
                            local_path,
                            document_id=job.document_id,
                            version_id=job.version_id,
                            organization_id=job.organization_id,
                            workspace_id=job.workspace_id,
                            display_name=getattr(job, "document_name", None),
                            abort_event=lease_lost,
                        )

                # Completion policy: a version may only become AVAILABLE when
                # the extraction produced searchable chunks. Zero chunks is an
                # ingestion FAILURE (retryable — a fallback config fix makes
                # the same file succeed): marking it completed would publish
                # an unsearchable version, and re-ingesting it would destroy
                # the previous vectors (upsert_chunks deletes before insert).
                if getattr(result, "chunks_indexed", 0) <= 0:
                    logger.error(
                        "Ingestion produced no searchable chunks for version %s; "
                        "marking failed (retryable)", job.version_id,
                    )
                    self._record_ingestion_failure(
                        job, worker_id,
                        "Ingestion produced no searchable chunks — check "
                        "extraction metrics and fallback (OCR/VLM) provider "
                        "configuration.",
                        retryable=True,
                    )
                    continue

                if self.state_manager.mark_completed(
                    job.version_id, worker_id,
                    extraction_metrics=result.extraction_metrics,
                ):
                    # Ledger embedding spend ONLY now that completion is
                    # fenced and committed — retries/lost-lease attempts
                    # never reach this line, so no double-charging.
                    self._record_completion_ledger(job, result)
                    self._shift_object_folder(job, "available")
                    completed += 1
                else:
                    logger.error("Lost ingestion claim before completing version %s", job.version_id)
            except Exception as exc:
                logger.exception("Ingestion failed for version %s", job.version_id)
                self._record_ingestion_failure(
                    job, worker_id, str(exc),
                    retryable=not self._is_permanent_error(exc),
                )
        return completed

    def _record_ingestion_failure(self, job: IngestionJob, worker_id: str,
                                 error_message: str, *, retryable: bool) -> None:
        """Mark the claim failed; on dead-letter, mirror the object into
        quarantined/ (the documented folder scheme for processing_failed).

        mark_failed is fenced: a worker whose claim was taken over gets
        False back and its error message is irrelevant (the successor
        records its own) — that case is logged, not silently dropped.
        """
        recorded = self.state_manager.mark_failed(
            job.version_id, worker_id, error_message, retryable=retryable,
        )
        if not recorded:
            logger.warning(
                "Failed to record ingestion failure for version %s — the "
                "claim was likely lost to another worker", job.version_id,
            )
            return
        if (not retryable) or (job.attempt_count >= self.state_manager.max_attempts):
            self._shift_object_folder(job, "processing_failed")

    @staticmethod
    def _is_permanent_error(exc: Exception) -> bool:
        """Deterministic failures that retrying cannot fix (dead-letter now
        instead of re-running the whole paid pipeline up to 5 times)."""
        message = str(exc).lower()
        # Schema/constraint failures (e.g. NOT NULL audit column drift between
        # services, missing column) are deterministic for this code version:
        # retrying would re-pay Docling/VLM/embedding costs and still fail.
        # Dead-letter immediately with the error recorded on the version.
        try:
            from sqlalchemy.exc import IntegrityError, ProgrammingError

            if isinstance(exc, (IntegrityError, ProgrammingError)):
                return True
        except ImportError:  # pragma: no cover - sqlalchemy is a hard dependency
            pass
        if any(
            marker in message
            for marker in (
                "null value in column",
                "violates not-null constraint",
                "column \"createdat\"",
                "does not exist",
            )
        ):
            return True
        if isinstance(exc, DocumentExtractionError):
            # Docling parse failures are deterministic for the same bytes:
            # a file that crashes the converter once will crash it on every
            # retry, each retry re-paying the full pipeline. Dead-letter now
            # (the error message is recorded on the version for triage).
            return any(
                marker in message
                for marker in (
                    "input file is empty",
                    "input file not found",
                    "exceeds maximum processing size",
                    "failed to extract",
                    "docling returned no document",
                )
            )
        if isinstance(exc, ValueError):
            return any(
                marker in message
                for marker in (
                    "organization_id is required",
                    "dimension mismatch",
                    "-dimensional embedding",
                    "version_id is required",
                    "number of chunks and embeddings must match",
                    "object not found in storage",
                )
            )
        return False

    @staticmethod
    def _record_completion_ledger(job: IngestionJob, result: IngestionResult) -> None:
        """Best-effort credit ledger for a *completed* ingestion (see credits.py)."""
        try:
            engines = (result.extraction_metrics or {}).get("engines") or []
            entry = next((e for e in engines if e.get("engine") == "remote_embeddings"), None)
            if entry is None:
                return
            prompt_tokens = int(entry.get("prompt_tokens") or 0)
            if prompt_tokens <= 0:
                return
            from document_service.credits import record_ingestion_usage

            record_ingestion_usage(
                organization_id=job.organization_id,
                workspace_id=job.workspace_id,
                version_id=job.version_id,
                provider=entry.get("provider_name") or "unknown",
                model=entry.get("model") or "unknown",
                prompt_tokens=prompt_tokens,
            )
        except Exception:
            logger.exception("Completion credit ledger failed for version %s", job.version_id)

    def run_worker_loop(
        self,
        worker_id: str | None = None,
        batch_size: int = 3,
        poll_interval_seconds: int = 10,
        stop_event: threading.Event | None = None,
    ) -> None:
        worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        stop = stop_event or threading.Event()
        logger.info("Starting DocuSama ingestion worker %s", worker_id)
        while not stop.is_set():
            try:
                processed = self.run_worker_once(worker_id, batch_size)
                if processed == 0:
                    # Jittered idle wait so several workers never poll in
                    # lockstep (thundering-herd guard).
                    stop.wait(poll_interval_seconds * random.uniform(0.75, 1.25))
            except KeyboardInterrupt:
                logger.info("Ingestion worker %s shutting down", worker_id)
                break
            except Exception:
                logger.exception("Ingestion worker loop failed")
                stop.wait(poll_interval_seconds * random.uniform(0.75, 1.25))

    @staticmethod
    def _canonical_from_text(text_result, path: Path, document_id: str, version_id: str | None, display_name: str | None) -> CanonicalDocument:
        elements = []
        for index, block in enumerate(text_result.blocks):
            element_type = (
                ElementType.HEADING if block.block_type == "heading"
                else ElementType.LIST_ITEM if block.block_type == "list_item"
                else ElementType.TEXT
            )
            elements.append(CanonicalElement(
                element_id=f"txt-{index:08d}",
                element_type=element_type,
                text=block.text,
                order=index,
                label=block.block_type,
                metadata={
                    "line_start": block.line_start,
                    "line_end": block.line_end,
                    "heading_level": block.heading_level,
                    "encoding": text_result.encoding,
                    "source": "text_parser",
                },
            ))
        return CanonicalDocument(
            document_id=document_id,
            version_id=version_id,
            file_name=display_name or path.name,
            media_type="txt",
            parser_name="text_parser",
            pages=[],
            elements=elements,
            metadata={"encoding": text_result.encoding},
        )

    @staticmethod
    def _renumber_by_page_order(canonical: CanonicalDocument) -> None:
        """Sort elements into page-aware reading order and re-number `order`.

        Sort key: (first page number, is-fallback, original order) — so a
        fallback lands at the END of its own page's content (before any
        later page), originals keep their relative order, and pageless
        elements sort last. Called ONCE after merging all fallbacks.
        """
        def sort_key(e: CanonicalElement) -> tuple:
            group = min(e.page_numbers) if e.page_numbers else 10**9
            category = 1 if e.metadata.get("fallback_generated") else 0
            return (group, category, e.order)

        canonical.elements.sort(key=sort_key)
        for position, element in enumerate(canonical.elements):
            element.order = position

    def _vision_provider(self):
        """Explicit vision-provider reference for call attribution.

        Primary: ``router.vision_provider`` (set by the OCR-first factory).
        Fallback for legacy wiring: a bound processor's ``__self__``.
        Tiered closures have no ``__self__`` — which is exactly why the
        explicit attribute exists.
        """
        router = getattr(self, "router", None)
        provider = getattr(router, "vision_provider", None)
        if provider is not None:
            return provider
        for proc in (
            getattr(router, "ocr_processor", None),
            getattr(router, "vision_processor", None),
        ):
            bound = getattr(proc, "__self__", None)
            if bound is not None:
                return bound
        return None

    @staticmethod
    def _vision_call_count(vision_provider) -> int:
        if vision_provider is None:
            return 0
        calls_count = getattr(vision_provider, "calls_count", None)
        if callable(calls_count):
            return int(calls_count())
        return len(getattr(vision_provider, "calls", []) or [])

    def _embedding_usage_snapshot(self) -> dict[str, int]:
        emb = getattr(self.embedding_manager, "provider", None)
        if emb is None:
            return {}
        snapshot_fn = getattr(emb, "usage_snapshot", None)
        if callable(snapshot_fn):
            try:
                snap = snapshot_fn()
                return {
                    "embedding_prompt_tokens": int(snap.get("embedding_prompt_tokens", 0)),
                    "embedding_requests": int(snap.get("embedding_requests", 0)),
                }
            except Exception:
                logger.debug("embedding usage_snapshot failed; falling back to counters")
        if hasattr(emb, "total_prompt_tokens"):
            return {
                "embedding_prompt_tokens": int(emb.total_prompt_tokens or 0),
                "embedding_requests": int(getattr(emb, "total_requests", 0) or 0),
            }
        return {}

    def _drain_vision_calls_from(self, vision_provider, start: int) -> list:
        """Return calls[start:] and prune them (bounded provider memory)."""
        if vision_provider is None:
            return []
        calls_since = getattr(vision_provider, "calls_since", None)
        discard = getattr(vision_provider, "discard_calls", None)
        if callable(calls_since):
            records = list(calls_since(start))
            if callable(discard):
                discard(start + len(records))
            return records
        calls = getattr(vision_provider, "calls", None)
        if calls is None:
            return []
        drained = list(calls[start:])
        del calls[: start + len(drained)]
        return drained

    def _fallback_provenance(self, output: Any | None = None,
                             vlm_ok_paths: set[str] | None = None) -> dict[str, Any]:
        """Provenance for a fallback output, by kind/source where knowable.

        Text-parser fallbacks are labelled ``text_parser`` (they were
        previously mislabelled as the VLM); OCR-only tiered output (no VLM
        provider configured) is labelled ``tesseract``. With a VLM
        configured, the tiered wrapper returns *local OCR text* whenever
        the OCR output was good enough to skip escalation — such outputs
        are labelled ``tesseract`` via ``vlm_ok_paths`` (the image paths
        that actually recorded a successful VLM call), so good local OCR
        is no longer billed/reported as VLM output.
        """
        metadata = getattr(output, "metadata", None) or {}
        if metadata.get("source") == "text_parser_fallback":
            return {"engine": "text_parser"}
        vision_provider = self._vision_provider()
        if vision_provider is None:
            # No VLM exists: tiered processors could only have produced OCR.
            if getattr(self.router, "ocr_processor", None) is not None or getattr(self.router, "vision_processor", None) is not None:
                return {"engine": "tesseract"}
            return {"engine": "nebius_vlm"}
        source_asset = getattr(output, "source_asset", None)
        if source_asset and str(source_asset) not in (vlm_ok_paths or set()):
            # A VLM exists but recorded no successful call for this image:
            # the tiered wrapper returned the local OCR text unchanged.
            return {"engine": "tesseract"}
        return {"engine": "nebius_vlm", "model": getattr(vision_provider, "model", None)}

    def _build_extraction_metrics(
        self,
        routing: Any,
        parser_name: str,
        vision_records: list | None = None,
    ) -> dict[str, Any]:
        """Assemble per-document extraction provenance + usage metrics.

        ``vision_records`` are THIS document's VisionCallRecords (locals in
        process_file, never shared instance state); page_no and asset_id are
        joined back by image path against routing outputs. Vectors/tokens
        only — no USD math (rates change; tokens don't). Embedding totals
        are assigned by the caller from its per-document delta afterwards
        (process_file owns the before/after snapshot around embed_chunks).
        """
        metrics: dict[str, Any] = {
            "engines": [],
            "totals": {
                "vision_calls": 0,
                "vision_prompt_tokens": 0,
                "vision_completion_tokens": 0,
            },
        }
        metrics["engines"].append({"engine": "primary_parser", "name": parser_name})

        vision_provider = self._vision_provider()
        records: list[Any] = list(vision_records or [])
        vision_engine: dict[str, Any] | None = None
        if vision_provider is not None:
            vision_engine = {
                "engine": "vision_fallback",
                "provider": type(vision_provider).__name__,
                "model": getattr(vision_provider, "model", None),
                "calls": [record.to_dict() for record in records],
            }
            metrics["engines"].append(vision_engine)
        for record in records:
            if record.status == "ok":
                metrics["totals"]["vision_calls"] += 1
                metrics["totals"]["vision_prompt_tokens"] += record.prompt_tokens or 0
                metrics["totals"]["vision_completion_tokens"] += record.completion_tokens or 0

        # Join call records to pages/assets by image path (mutates entries).
        path_to_page: dict[str, tuple[int | None, str | None]] = {}
        for output in routing.fallback_outputs:
            if output.source_asset:
                path_to_page[output.source_asset] = (output.page_no, output.metadata.get("asset_id"))
        if vision_engine is not None:
            for entry in vision_engine["calls"]:
                page_no, asset_id = path_to_page.get(entry["image_path"], (None, None))
                entry["page_no"] = page_no
                entry["asset_id"] = asset_id

        return metrics

    def _merge_fallback_content(self, canonical: CanonicalDocument, routing: Any,
                                vlm_ok_paths: set[str] | None = None) -> None:
        """Merge OCR/VLM or plain-text fallback outputs without replacing Docling items.

        Fallback elements are INSERTED at their page position (not appended):
        the chunker processes elements by ``order``, so an OCR transcription
        appended at the end would read as the last section of the document
        instead of sitting where it belongs (e.g. between the paragraphs of
        page 3 it was transcribed from). Position heuristic: before the first
        element that belongs to a LATER page — i.e. the fallback lands at the
        end of its own page's content, preserving reading order.

        ``vlm_ok_paths`` are the image paths that recorded a successful VLM
        call for THIS document; outputs from other paths were produced by
        the local OCR tier (see _fallback_provenance).
        """
        fallback_elements: list[CanonicalElement] = []
        for index, output in enumerate(routing.fallback_outputs):
            kind = output.kind
            element_type = (
                ElementType.HEADING if kind == "heading"
                else ElementType.LIST_ITEM if kind == "list_item"
                else ElementType.PICTURE if kind == "vision_description"
                else ElementType.TEXT
            )
            element_id = f"fallback-{index:08d}"
            fallback_elements.append(CanonicalElement(
                element_id=element_id,
                element_type=element_type,
                text=output.text,
                # Provisional order = fallback sequence; the single
                # renumbering pass below assigns final reading positions.
                order=index,
                page_numbers=[output.page_no] if output.page_no is not None else [],
                label=kind,
                metadata={
                    **output.metadata,
                    "source_asset": output.source_asset,
                    "fallback_generated": True,
                    "extraction": self._fallback_provenance(output, vlm_ok_paths),
                },
            ))
        canonical.elements.extend(fallback_elements)
        # ONE page-aware renumbering pass (the old code re-sorted the whole
        # document after every single fallback — O(F·E log E)).
        self._renumber_by_page_order(canonical)
        pages_by_no = {p.page_no: p for p in canonical.pages}
        for element in fallback_elements:
            if not element.page_numbers:
                continue
            page_no = element.page_numbers[0]
            page = pages_by_no.get(page_no)
            if page is None:
                page = CanonicalPage(page_no=page_no)
                canonical.pages.append(page)
                pages_by_no[page_no] = page
            page.element_ids.append(element.element_id)
        canonical.pages.sort(key=lambda p: p.page_no)

        # Preserve exact CSV rows if Docling did not identify a table.
        if routing.csv_data and not any(e.element_type == ElementType.TABLE for e in canonical.elements):
            headers = routing.csv_data.headers
            rows = [headers] + routing.csv_data.rows
            cells = []
            for row_index, row in enumerate(rows):
                for column_index, value in enumerate(row):
                    cells.append({
                        "text": value,
                        "row": row_index,
                        "column": column_index,
                        "row_span": 1,
                        "col_span": 1,
                        "column_header": row_index == 0,
                        "row_header": False,
                    })
            canonical.elements.append(CanonicalElement(
                element_id="csv-fallback-table",
                element_type=ElementType.TABLE,
                order=len(canonical.elements),
                label="csv_table",
                table_data={"num_rows": len(rows), "num_cols": len(headers), "cells": cells},
                metadata={
                    "source": "csv_parser_fallback",
                    "delimiter": routing.csv_data.delimiter,
                    # So table chunks report the engine that actually
                    # produced the rows instead of the primary parser.
                    "extraction": {"engine": "csv_parser"},
                },
            ))

    @staticmethod
    def _ingestion_summary(
        canonical: CanonicalDocument,
        pdf_profile_dict: dict[str, Any] | None,
        quality_report: Any,
        pii_report: Any,
        secrets_report: Any,
        extraction_metrics: dict[str, Any],
        indexed_count: int,
    ) -> dict[str, Any]:
        """Assemble ingestion_summary.json from POST-REDACTION state only.

        ``canonical.metadata`` stores the same dict objects the scanners
        redacted in place (document_profile / classification / routing), so
        reading them back here guarantees the summary can never reintroduce
        raw fallback text that the redaction pass removed. pdf_profile is
        counts/dimensions only (no content text); the scanner reports carry
        categories/offsets, never matched text.
        """
        return {
            "document_profile": canonical.metadata.get("document_profile"),
            "pdf_profile": pdf_profile_dict,
            "classification": canonical.metadata.get("classification"),
            "routing": canonical.metadata.get("routing"),
            "extraction_metrics": extraction_metrics,
            "quality_report": quality_report.to_dict(),
            "pii_report": pii_report.to_dict(),
            "secrets_report": secrets_report.to_dict(),
            "chunks_created": extraction_metrics.get("totals", {}).get("chunks_created", 0),
            "chunks_indexed": indexed_count,
            "warnings": canonical.warnings,
        }

    @staticmethod
    def _write_bytes(path: Path, payload: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = path.with_suffix(path.suffix + ".tmp")
        with temp_path.open("wb") as handle:
            handle.write(payload)
        os.replace(temp_path, path)

    @staticmethod
    def _upload_derived_artifacts(version_id: str, artifacts: dict[str, bytes]) -> None:
        """Mirror derived artifacts to R2 (best-effort): derived/<version_id>/<file>.
        Local copies under the artifact root remain the fallback when R2 is
        unreachable, so a failed upload never fails the ingestion job."""
        if not version_id:
            return
        from document_service.utils.object_storage import upload_object
        for name, body in artifacts.items():
            key = f"derived/{version_id}/{name}"
            if not upload_object(key, body):
                logger.warning("Derived artifact upload skipped: %s", key)

    @staticmethod
    def _missing_version_id():
        raise ValueError("version_id is required when indexing chunks")

    def _shift_object_folder(self, job: IngestionJob, status_value: str) -> None:
        """Shift the R2 object to the folder matching ``status_value`` once
        the version has settled there, and sync objectKey/storage_path.

        Best-effort: the DB already reflects the new status, so a failed
        move is logged loudly and left for manual reconciliation rather
        than failing the job (keys keep pointing at the old location,
        where the file still is). The key sync is fenced by the key we
        claimed: a zombie worker whose job was taken over cannot overwrite
        the successor's keys.
        """
        from datetime import datetime

        from document_service.database import engine
        from document_service.utils.object_storage import build_object_key, move_object
        from sqlalchemy import text as sql_text

        if not job.object_key:
            return
        try:
            target = build_object_key(
                str(job.organization_id),
                str(job.document_id),
                str(job.version_id),
                status_value,
            )
            if target == job.object_key:
                return
            move_object(job.object_key, target)
            with engine.begin() as connection:
                row = connection.execute(sql_text("""
                    UPDATE document_versions
                    SET "objectKey" = :target,
                        storage_path = :target,
                        "modifiedAt" = :now
                    WHERE "versionId" = :version_id
                      AND status = :status::document_version_status
                      AND "objectKey" = :old_key
                      AND storage_path = :old_key
                    RETURNING "objectKey"
                """), {
                    "target": target,
                    "now": datetime.now(UTC),
                    "version_id": job.version_id,
                    "status": status_value,
                    "old_key": job.object_key,
                }).first()
                if row is None:
                    # The fenced sync matched nothing. Either the keys were
                    # already synced (idempotent re-run) or the row changed
                    # under us — disambiguate so a real divergence is loud,
                    # not logged as success (the old code logged "Moved"
                    # unconditionally either way).
                    current = connection.execute(sql_text(
                        'SELECT "objectKey" FROM document_versions WHERE "versionId" = :version_id'
                    ), {"version_id": job.version_id}).first()
                    if current and current[0] == target:
                        logger.info(
                            "Object keys for version %s already point at %s; no sync needed",
                            job.version_id, target,
                        )
                    else:
                        logger.error(
                            "R2 folder shift applied (%s -> %s) but the DB keys for "
                            "version %s were NOT synced (row says %s); manual "
                            "reconciliation required",
                            job.object_key, target, job.version_id,
                            current[0] if current else "<missing row>",
                        )
                    return
            logger.info(
                "Moved version %s to %s storage: %s", job.version_id, status_value, target,
            )
        except Exception:
            logger.exception(
                "R2 folder shift FAILED for version %s: %s. "
                "Object left at its previous location.",
                job.version_id, job.object_key,
            )

    def _move_to_safe(self, job: IngestionJob) -> None:
        """Back-compat wrapper: shift the completed version into safe/."""
        self._shift_object_folder(job, "available")

    @contextmanager
    def _lease_heartbeat(self, job: IngestionJob, worker_id: str):
        """Renew the ingestion lease while processing runs.

        Yields a ``lease_lost`` event that process_file polls between
        stages: when the lease is lost (another worker took over after a
        transient DB outage or a long hang), the zombie stops before the
        next expensive stage instead of re-paying Docling/VLM/embedding
        costs for a version whose completion will be fenced out anyway.
        """
        lease_lost = threading.Event()
        stop = threading.Event()
        interval = max(5, self.state_manager.lease_seconds // 3)
        started_at = time.monotonic()
        # Absolute cap so a hung job stops holding its lease forever.
        max_duration = float(self.state_manager.lease_seconds * 8)

        def renew() -> None:
            while not stop.wait(interval):
                if (time.monotonic() - started_at) > max_duration:
                    logger.error(
                        "Ingestion job timeout exceeded for version %s; "
                        "lease renewal stopped for takeover",
                        job.version_id,
                    )
                    return
                try:
                    renewed = self.state_manager.renew_lease(job.version_id, worker_id)
                except Exception:
                    # Transient DB errors must not kill the heartbeat thread
                    # (the old code died silently and lost the lease).
                    logger.exception("Ingestion lease renewal failed for version %s", job.version_id)
                    continue
                if not renewed:
                    logger.error("Ingestion lease lost for version %s", job.version_id)
                    lease_lost.set()
                    return

        thread = threading.Thread(target=renew, name="docusama-lease-heartbeat", daemon=True)
        thread.start()
        try:
            yield lease_lost
        finally:
            stop.set()
            thread.join(timeout=2)

    @staticmethod
    def _abort_if_lease_lost(abort_event, stage: str) -> None:
        """Cancel processing between stages when the claim was taken over."""
        if abort_event is not None and abort_event.is_set():
            raise RuntimeError(
                f"Ingestion lease lost before {stage}; aborting so the "
                "claiming worker owns the version exclusively"
            )


if __name__ == "__main__":
    # Single wiring path: the standalone worker uses the SAME factory as
    # main.py (OCR-first tiered processors, parallel settings, readiness).
    import signal

    from document_service.config import get_settings
    from document_service.main import build_ingestion_pipeline

    _settings = get_settings()
    worker = build_ingestion_pipeline()
    if worker is None:
        raise SystemExit(
            "Ingestion pipeline unavailable (see logs); refusing to start "
            "a worker that cannot embed/index documents."
        )

    # SIGTERM/SIGINT drain (the same contract as the main worker): set the
    # stop event, let the loop exit at the next poll boundary instead of
    # being killed mid-document.
    _stop = threading.Event()

    def _handle(signum, _frame):
        logger.info("Received signal %s; draining standalone ingestion worker...", signum)
        _stop.set()

    try:
        signal.signal(signal.SIGTERM, _handle)
        signal.signal(signal.SIGINT, _handle)
    except (ValueError, OSError):
        # Not the main thread / unsupported platform — signals unavailable.
        pass

    worker.run_worker_loop(
        batch_size=int(_settings.ingestion_batch_size),
        poll_interval_seconds=int(_settings.ingestion_poll_interval),
        stop_event=_stop,
    )
    logger.info("Standalone ingestion worker stopped")
