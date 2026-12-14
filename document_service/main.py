"""Document Service - Background Task Entry Point.

This service runs as a background worker with two independent stages:
1. Security stage: claim UPLOADED/SECURITY_PENDING versions, validate +
   AV-scan them, then transition to INGESTING (pass) or SECURITY_FAILED
   (fail/quarantine).
2. Ingestion stage: parse -> profile -> OCR/VLM fallbacks (OCR first, VLM
   escalation only) -> chunk -> embed -> index -> AVAILABLE.

The stages run in separate threads (see run_worker_loop) so a security
backlog can never starve ingestion. Both stages claim work atomically with
leases + worker fencing (FOR UPDATE SKIP LOCKED).
"""

# Running as a script (``python main.py``) puts this directory on
# sys.path[0]; the absolute ``document_service.*`` imports below need the
# REPO ROOT (this directory's parent) importable instead. ``python -m
# document_service.main`` from the repo root sets __package__ and skips
# this bootstrap.
if __package__ in (None, ""):
    import sys as _sys
    from pathlib import Path as _Path

    _repo_root = str(_Path(__file__).resolve().parent.parent)
    if _repo_root not in _sys.path:
        _sys.path.insert(0, _repo_root)

import logging
import os
import random
import signal
import socket
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from document_service.config import get_settings
from document_service.database import get_db_sync, init_db
from document_service.models import DocumentVersion, DocumentVersionStatus, MediaType
from document_service.security import DocumentSecurityOrchestrator, SecurityCheckResult, SecurityConfig
from document_service.security.scanners.antivirus import ClamAVScanner

# Canonical mapping from the DB MediaType enum to real MIME types AND the
# file extension used when staging downloads for validation/AV scanning.
# Single source of truth so mime and staged extension can never disagree.
MEDIA_TYPE_MAP = {
    MediaType.PDF: ("application/pdf", ".pdf"),
    MediaType.DOCX: ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".docx"),
    MediaType.TXT: ("text/plain", ".txt"),
    MediaType.MD: ("text/markdown", ".md"),
    MediaType.PNG: ("image/png", ".png"),
    MediaType.HTML: ("text/html", ".html"),
    MediaType.CSV: ("text/csv", ".csv"),
    MediaType.XLSX: ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xlsx"),
    MediaType.PPTX: ("application/vnd.openxmlformats-officedocument.presentationml.presentation", ".pptx"),
}

settings = get_settings()

# Configure logging (level honoured from LOG_LEVEL env/.env)
_log_level = getattr(logging, str(settings.log_level or "INFO").upper(), logging.INFO)
logging.basicConfig(
    level=_log_level,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("document-service")

# Set by SIGTERM/SIGINT handlers in main(); loops poll it for graceful drain.
_STOP_EVENT = threading.Event()
# Readiness for the optional health server: True only when an ingestion
# pipeline was built successfully (security-only mode is NOT ready).
_PIPELINE_READY = False

_METRICS: dict[str, int] = {}
_METRICS_LOCK = threading.Lock()


def _inc_metric(name: str, amount: int = 1) -> None:
    with _METRICS_LOCK:
        _METRICS[name] = _METRICS.get(name, 0) + int(amount)


def _metrics_snapshot() -> dict[str, int]:
    with _METRICS_LOCK:
        return dict(_METRICS)


class _HealthHandler(BaseHTTPRequestHandler):
    """Stdlib-only /healthz (liveness), /readyz (DB + ingestion pipeline),
    and /metrics (text counters) for the optional HEALTH_PORT server."""

    def log_message(self, fmt, *args):  # keep worker logs clean
        pass

    def _send_json(self, code: int, payload: dict) -> None:
        import json as _json

        body = _json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802 (stdlib handler naming)
        path = (self.path or "").split("?", 1)[0]
        if path == "/healthz":
            self._send_json(200 if not _STOP_EVENT.is_set() else 503,
                            {"status": "stopping" if _STOP_EVENT.is_set() else "ok"})
        elif path == "/readyz":
            db_ok = False
            try:
                from document_service.database import engine as _engine
                from sqlalchemy import text as _text

                with _engine.connect() as conn:
                    conn.execute(_text("SELECT 1"))
                db_ok = True
            except Exception:
                db_ok = False
            ready = db_ok and _PIPELINE_READY and not _STOP_EVENT.is_set()
            self._send_json(200 if ready else 503, {
                "ready": ready,
                "database": db_ok,
                "ingestion_pipeline": _PIPELINE_READY,
            })
        elif path == "/metrics":
            lines = [f"docusama_{k} {v}" for k, v in sorted(_metrics_snapshot().items())]
            body = ("\n".join(lines) + "\n").encode() if lines else b""
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self._send_json(404, {"error": "not found"})


def _start_health_server() -> None:
    port = int(getattr(settings, "health_port", 0) or 0)
    if port <= 0:
        return
    server = ThreadingHTTPServer(("0.0.0.0", port), _HealthHandler)
    thread = threading.Thread(target=server.serve_forever, name="docusama-health", daemon=True)
    thread.start()
    logger.info("Health/metrics server listening on port %d", port)


@contextmanager
def get_db_session():
    """Context manager for database session (explicit rollback on error)."""
    db = get_db_sync()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def fetch_pending_versions(limit: int = 10, worker_id: str | None = None) -> list:
    """Atomically claim document versions queued for security checks, oldest first.

    UPLOADED is the canonical queue state (fresh uploads AND retries -
    retries are distinguished by retry_count > 0). SECURITY_PENDING only ever
    appears as a crash-recovery leftover. PENDING rows are deliberately NOT
    claimed: PENDING means the backend multipart upload is still in flight
    (object not yet assembled at the pending/ key) — the backend flips the
    version to UPLOADED only after finish_upload + the pending→unprocessed
    move, and claiming earlier races that transition (404 downloads, fencing
    rejects when the backend flips status mid-scan).

    Claiming is atomic: FOR UPDATE SKIP LOCKED + status flip to
    SECURITY_RUNNING in the same transaction. Two workers can never claim the
    same version, and a claimed version is recoverable because the claim
    itself is the state change (no separate "mark running" step to crash on).
    The claim records `security_worker_id`, which fences every subsequent
    status transition — an expired-lease takeover by another worker cannot
    have its result overwritten by the previous (zombie) worker.
    """
    from document_service.database import engine
    from sqlalchemy import text

    if not worker_id:
        worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
    now = datetime.now(UTC)
    max_retries = int(getattr(settings, "security_max_retries", 5) or 5)

    with engine.begin() as connection:
        # Crash recovery first: a worker that died mid-check leaves rows in
        # security_running with a stale lease. Two sweeps:
        #   (a) rows that have ALSO exhausted the retry budget are
        #       dead-lettered — a version whose claim keeps dying (a poison
        #       file crashing the worker) must not loop forever;
        #   (b) the rest are requeued for re-claiming, with the attempt
        #       counted and a short cooldown so the crash loop cannot run
        #       back-to-back at full poll speed.
        # Legacy rows (pre-fencing) may carry NO lease at all — they are
        # recoverable too, since every new claim always sets one.
        connection.execute(text("""
            UPDATE document_versions
            SET status = 'security_failed'::document_version_status,
                quarantine_reason = 'Security check repeatedly interrupted '
                    'before completing; retry budget exhausted',
                security_worker_id = NULL,
                security_claimed_at = NULL,
                security_lease_expires_at = NULL,
                security_next_retry_at = NULL,
                "modifiedAt" = :now
            WHERE status = 'security_running'::document_version_status
              AND (security_lease_expires_at IS NULL
                   OR security_lease_expires_at <= :now)
              AND retry_count >= :max_retries
        """), {"now": now, "max_retries": max_retries})

        connection.execute(text("""
            UPDATE document_versions
            SET status = 'security_pending'::document_version_status,
                retry_count = COALESCE(retry_count, 0) + 1,
                security_next_retry_at = :cooldown_until,
                "modifiedAt" = :now
            WHERE status = 'security_running'::document_version_status
              AND (security_lease_expires_at IS NULL
                   OR security_lease_expires_at <= :now)
        """), {
            "now": now,
            # Modest anti-burst cooldown for interrupted scans (the
            # exception/RETRY requeue paths use the full exponential
            # schedule; a crashed worker only deserves a short spacing).
            "cooldown_until": now + timedelta(seconds=random.uniform(30, 90)),
        })

        rows = connection.execute(text("""
            WITH candidates AS (
                SELECT dv."versionId"
                FROM document_versions AS dv
                WHERE dv.status IN ('uploaded', 'security_pending')
                  AND (dv.security_next_retry_at IS NULL
                       OR dv.security_next_retry_at <= :now)
                ORDER BY dv."createdAt" ASC, dv."versionId" ASC
                LIMIT :batch_size
                FOR UPDATE SKIP LOCKED
            )
            UPDATE document_versions AS dv
            SET status = 'security_running'::document_version_status,
                security_claimed_at = :now,
                security_lease_expires_at = :lease_expires,
                security_worker_id = :worker_id,
                security_next_retry_at = NULL,
                "modifiedAt" = :now
            FROM candidates
            WHERE dv."versionId" = candidates."versionId"
            RETURNING dv."versionId"
        """), {
            "batch_size": limit,
            "now": now,
            "lease_expires": now + timedelta(seconds=900),
            "worker_id": worker_id,
        }).fetchall()

    if not rows:
        return []
    claimed_ids = [row[0] for row in rows]

    # Load the claimed versions through the ORM (detached, like before).
    with get_db_session() as db:
        versions = db.query(DocumentVersion).filter(
            DocumentVersion.versionId.in_(claimed_ids)
        ).order_by(DocumentVersion.createdAt.asc()).all()
        for v in versions:
            db.expunge(v)
        return versions


def update_version_status(version_id: uuid.UUID, status: DocumentVersionStatus,
                          quarantine_reason: str | None = None,
                          retry_count: int | None = None,
                          worker_id: str | None = None,
                          file_hash: str | None = None,
                          next_retry_at: datetime | None = None) -> bool:
    """Update document version status and shift the R2 object folder to match.

    Lease fencing: a row that is claimed (security_worker_id set) can only
    be transitioned by its owner — a worker whose lease expired and whose
    claim was taken over by another worker cannot overwrite the newer
    owner's state, and an unfenced call (worker_id=None) against a claimed
    row is rejected outright rather than silently bypassing the owner
    check. Transitions out of SECURITY_RUNNING also clear the lease
    columns (no stale claim fields on terminal states).

    ``next_retry_at`` schedules the earliest re-claim for requeued versions
    (equal-jitter exponential backoff); it is always assigned so terminal
    states never carry a stale schedule.

    Invariant: objectKey/storage_path always point to the key where the file
    actually exists. If the R2 move fails, the old key is kept (file still
    there) and the failure is logged loudly.

    Fencing is atomic: on PostgreSQL the row is locked with
    ``SELECT … FOR UPDATE`` *before* the owner check and the object move, so
    a takeover cannot interleave between check and commit. If the commit
    fails after a successful move, a compensating move back is attempted.
    """
    moved = False
    move_from_key: str | None = None
    move_to_key: str | None = None
    try:
        with get_db_session() as db:
            query = db.query(DocumentVersion).filter(
                DocumentVersion.versionId == version_id
            )
            try:
                is_postgres = db.get_bind().dialect.name == "postgresql"
            except Exception:
                is_postgres = False
            if is_postgres:
                query = query.with_for_update()
            version = query.first()
            if not version:
                logger.warning("Version %s not found", version_id)
                return False

            row_owner = getattr(version, "security_worker_id", None)
            if worker_id is None and row_owner is not None:
                # The row is claimed: an unfenced transition must never be
                # able to silently bypass the owner check (the old code
                # skipped fencing entirely whenever worker_id was None).
                logger.warning(
                    "Version %s status change to %s REJECTED: row is claimed by %r "
                    "but no worker_id was supplied",
                    version_id, status.value, row_owner,
                )
                return False

            if worker_id is not None:
                owner = (version.status, version.security_worker_id)
                if owner != (DocumentVersionStatus.SECURITY_RUNNING, worker_id):
                    logger.warning(
                        "Version %s status change to %s REJECTED: lease owned by %r in state %r, claimant was %r",
                        version_id, status.value, version.security_worker_id,
                        version.status.value if version.status else None, worker_id,
                    )
                    return False

            old_status = version.status
            old_key = version.objectKey
            new_key = old_key

            if old_status != status and old_key:
                from document_service.models import Document
                from document_service.utils.object_storage import build_object_key, move_object

                document = db.query(Document).filter(
                    Document.id == version.documentId
                ).first()
                if document:
                    candidate_key = build_object_key(
                        str(document.organizationId),
                        str(document.id),
                        str(version.versionId),
                        status.value,
                    )
                    if candidate_key != old_key:
                        try:
                            move_object(old_key, candidate_key)
                            new_key = candidate_key
                            moved = True
                            move_from_key = old_key
                            move_to_key = candidate_key
                        except Exception as move_exc:
                            # Move failed: keep old key (file still exists there),
                            # commit the status change, and surface the error.
                            # A definite 404 (object absent at the old key) is
                            # expected for never-uploaded rows — warn without a
                            # traceback instead of spamming ERROR on every retry.
                            _code = str(
                                getattr(move_exc, "response", {}).get("Error", {}).get("Code", "")
                            ) if hasattr(move_exc, "response") else ""
                            if _code in ("404", "NoSuchKey", "NotFound"):
                                logger.warning(
                                    "R2 folder shift skipped (source object missing) for version %s: %s -> %s",
                                    version_id, old_key, candidate_key,
                                )
                            else:
                                logger.exception(
                                    "R2 folder shift FAILED for version %s: %s -> %s. Keys kept at old location.",
                                    version_id, old_key, candidate_key,
                                )
                else:
                    logger.warning(
                        "Document %s not found; cannot compute new object key for version %s. Status updated without move.",
                        version.documentId, version_id,
                    )

            version.status = status
            version.objectKey = new_key
            version.storage_path = new_key
            version.modifiedAt = datetime.now(UTC)
            if file_hash:
                version.hash = file_hash
            if quarantine_reason:
                version.quarantine_reason = quarantine_reason
            elif status != DocumentVersionStatus.SECURITY_FAILED:
                # Clear stale quarantine text on pass/retry transitions.
                version.quarantine_reason = None
            if retry_count is not None:
                version.retry_count = retry_count
            # Always assign the re-claim schedule: requeue paths pass a
            # jittered delay; every other transition clears it.
            version.security_next_retry_at = next_retry_at
            if old_status == DocumentVersionStatus.SECURITY_RUNNING:
                # Leaving the security stage: clear the claim (owner, lease)
                # so terminal states never carry stale fencing data.
                version.security_worker_id = None
                version.security_claimed_at = None
                version.security_lease_expires_at = None
            db.commit()
            return True
    except Exception:
        # Compensating action: if the object was moved but the DB commit
        # failed (transaction rolled back by get_db_session), try to move
        # it back so objectKey never dangles.
        if moved and move_from_key and move_to_key:
            try:
                from document_service.utils.object_storage import move_object

                move_object(move_to_key, move_from_key)
                logger.warning(
                    "Compensating R2 move-back completed for version %s", version_id,
                )
            except Exception:
                logger.exception(
                    "Compensating R2 move-back FAILED for version %s (%s -> %s); manual reconciliation required",
                    version_id, move_to_key, move_from_key,
                )
        logger.exception("Failed to update version %s status", version_id)
        return False


def update_version_status_with_retry(version_id: uuid.UUID, status: DocumentVersionStatus,
                                     retry_count: int, quarantine_reason: str | None = None,
                                     worker_id: str | None = None,
                                     next_retry_at: datetime | None = None) -> bool:
    """Update document version status with retry count and backoff schedule."""
    return update_version_status(version_id, status, quarantine_reason, retry_count,
                                 worker_id=worker_id, next_retry_at=next_retry_at)


@contextmanager
def _security_lease_heartbeat(version_id: uuid.UUID, worker_id: str | None):
    """Renew the security lease while a long scan (ClamAV, VLM) runs —
    mirrors the ingestion lease heartbeat. If the lease is lost (another
    worker took over), renewal fails loudly so the scan result will not be
    accepted (fencing rejects it).

    With no worker_id (unclaimed direct calls, e.g. tests) this is a no-op:
    there is no lease to renew. Renewals also stop after
    ``security_job_timeout_seconds`` so a hung scan releases its lease for
    takeover instead of being kept alive forever by this thread.
    """
    if not worker_id:
        yield
        return

    from document_service.database import engine
    from sqlalchemy import text

    stop = threading.Event()
    interval = 60.0
    started_at = time.monotonic()
    max_duration = float(getattr(settings, "security_job_timeout_seconds", 0) or 0)

    def renew() -> None:
        while not stop.wait(interval):
            if max_duration > 0 and (time.monotonic() - started_at) > max_duration:
                logger.error(
                    "Security job timeout exceeded for version %s (worker %s); "
                    "lease renewal stopped so the job can be taken over",
                    version_id, worker_id,
                )
                return
            try:
                now = datetime.now(UTC)
                with engine.begin() as connection:
                    row = connection.execute(text("""
                        UPDATE document_versions
                        SET security_lease_expires_at = :expires,
                            "modifiedAt" = :now
                        WHERE "versionId" = :version_id
                          AND status = 'security_running'::document_version_status
                          AND security_worker_id = :worker_id
                        RETURNING "versionId"
                    """), {
                        "expires": now + timedelta(seconds=900),
                        "now": now,
                        "version_id": version_id,
                        "worker_id": worker_id,
                    }).first()
                if row is None:
                    logger.error(
                        "Security lease LOST for version %s (worker %s) — a takeover likely occurred",
                        version_id, worker_id,
                    )
                    return
            except Exception:
                logger.exception("Security lease renewal failed for version %s", version_id)

    thread = threading.Thread(target=renew, name="docusama-security-lease-heartbeat", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=2)


def download_file_from_r2(object_key: str, local_path: str) -> bool:
    """Download file from R2 to local path for security checking."""
    try:
        from document_service.utils.object_storage import get_object
        return get_object(object_key, local_path)
    except Exception as e:
        logger.exception("Failed to download file %s: %s", object_key, e)
        return False


def run_security_checks_on_version(version, security_orchestrator: DocumentSecurityOrchestrator) -> dict:
    """Run security checks on a document version.

    Returns:
        dict with keys: 'status' (PASS/FAIL/QUARANTINE), 'reason', 'details', 'temp_path' (if PASS)
    """
    if not version.storage_path:
        return {
            "status": "FAIL",
            "reason": "No storage path available for security check",
            "details": "Document version has no storage path"
        }

    # Extension must reflect THIS VERSION's mediaType, not the document name.
    # A PDF uploaded as a new version of a PNG document must be staged as
    # .pdf - the document name still says .png (it's just a display label),
    # and staging it as .png would fail extension-vs-MIME validation.
    import os
    import tempfile

    # MIME type from the shared map, derived from THIS version's mediaType.
    # Checked BEFORE staging/downloading so an unsupported type neither
    # wastes a download nor leaks a temp file.
    media_entry = MEDIA_TYPE_MAP.get(version.mediaType)
    if not media_entry:
        return {
            "status": "FAIL",
            "reason": "Unsupported media type",
            "details": f"MediaType {version.mediaType.value if getattr(version, 'mediaType', None) else None} has no MIME mapping"
        }
    mime_type, suffix = media_entry

    # Definite absence (404) is permanent for an UPLOADED version — the
    # backend only flips uploaded after finish_upload, so a missing object
    # means a wrong key or a deleted upload, not a transient hiccup.
    # Retrying it 5x just burns cycles; fail deterministically instead.
    # Inconclusive checks (None) fall through to the download RETRY path.
    from document_service.utils.object_storage import object_exists

    if object_exists(version.storage_path) is False:
        return {
            "status": "FAIL",
            "reason": "Object not found in storage",
            "details": f"No object at {version.storage_path}",
        }

    shared_temp_dir = settings.security_scan_dir
    os.makedirs(shared_temp_dir, exist_ok=True)

    temp_path = None
    with tempfile.NamedTemporaryFile(delete=False, dir=shared_temp_dir, suffix=suffix) as tmp:
        temp_path = tmp.name

    try:
        # Download file
        if not download_file_from_r2(version.storage_path, temp_path):
            return {
                "status": "RETRY",  # transient: network/storage hiccup, worth re-trying
                "reason": "Failed to download file for security check",
                "details": f"Could not download {version.storage_path}"
            }

        # Get document name for the orchestrator
        document_name = "unknown"
        try:
            with get_db_session() as db:
                from document_service.models import Document
                doc = db.query(Document).filter(Document.id == version.documentId).first()
                if doc:
                    document_name = doc.document_name
        except Exception:
            logger.exception(
                "Failed to load document name for version %s; using placeholder",
                getattr(version, "versionId", "?"),
            )

        # Run security check using orchestrator
        report = security_orchestrator.inspect(temp_path, mime_type=mime_type, filename=document_name)

        if report.result == SecurityCheckResult.PASS:
            return {
                "status": "PASS",
                "reason": "Security check passed",
                "details": "File is safe for processing",
                "checks": report.checks,
                "sha256": getattr(report, "sha256", None),
            }
        else:
            # Always surface the specific reason (quarantine AND fail);
            # failed check names are appended so the UI can show detail.
            reason = report.reason or "Security check failed"
            failed_checks = [k for k, v in (report.checks or {}).items() if not v]
            if failed_checks:
                reason += f" (failed: {', '.join(failed_checks)})"

            # details can be a dict (orchestrator details) - stringify for DB
            details = report.details
            if isinstance(details, dict):
                parts = []
                for k, v in details.items():
                    if k == "format_validation" and isinstance(v, dict):
                        continue  # redundant with reason
                    parts.append(f"{k}: {v}")
                details = "; ".join(parts) if parts else None

            return {
                "status": report.result.value,
                "reason": reason,
                "details": details,
                "checks": report.checks,
                "sha256": getattr(report, "sha256", None),
            }
    except Exception as e:
        logger.exception("Security check failed with exception: %s", e)
        return {
            "status": "FAIL",
            "reason": f"Security check error: {str(e)}",
            "details": str(e),
        }
    finally:
        # The staged temp file has served its purpose on EVERY path
        # (pass/retry/fail/exception); the source of truth remains in R2.
        if temp_path:
            try:
                os.unlink(temp_path)
            except OSError:
                pass


def process_version(version, security_orchestrator: DocumentSecurityOrchestrator,
                    worker_id: str | None = None) -> bool:
    """Process a single document version through security checks.

    The version is already claimed (status=security_running, lease + worker id
    set by fetch_pending_versions); this function must not re-claim. The
    heartbeat renews the lease during long scans; every status transition
    carries the worker id so fencing can reject stale claimants.
    """
    # Claimed versions carry their fencing identity on the row; fall back to
    # it so direct callers cannot accidentally bypass fencing.
    if not worker_id:
        worker_id = getattr(version, "security_worker_id", None)
    logger.info("Processing version %s (document: %s)", version.versionId, version.documentId)

    with _security_lease_heartbeat(version.versionId, worker_id):
        # Run security checks
        result = run_security_checks_on_version(version, security_orchestrator)
        # Normalize: result["status"] is a SecurityCheckResult enum value ("pass"/"fail"/"quarantine")
        result_status = str(result["status"]).lower()

        if result_status == "pass":
            # Security passed - hand off to the ingestion worker. The version only
            # becomes AVAILABLE after ingestion completes (mark_completed in
            # ingestion/state_manager.py sets available + ingested_at).
            success = update_version_status(version.versionId, DocumentVersionStatus.INGESTING,
                                            worker_id=worker_id,
                                            file_hash=result.get("sha256"))
            if success:
                _inc_metric("security_pass")
                logger.info("Version %s passed security checks, queued for ingestion (INGESTING)", version.versionId)
            else:
                _inc_metric("security_transition_rejected")
            return success

        elif result_status == "quarantine":
            # Security failed critically - mark as SECURITY_FAILED
            reason = result.get("reason", "Security check failed")
            success = update_version_status(
                version.versionId,
                DocumentVersionStatus.SECURITY_FAILED,
                quarantine_reason=reason,
                worker_id=worker_id,
                file_hash=result.get("sha256"),
            )
            if success:
                _inc_metric("security_failed")
                logger.warning("Version %s security failed: %s", version.versionId, reason)
            return success

        elif result_status == "retry":
            # Transient failure (e.g. download hiccup): requeue for another pass
            # with jittered exponential backoff — these are the only failures
            # worth retrying; deterministic format/policy violations
            # quarantine immediately instead.
            max_retries = int(getattr(settings, "security_max_retries", 5) or 5)
            current = int(getattr(version, "retry_count", 0) or 0)
            if current >= max_retries:
                reason = result.get("reason") or "Repeated transient failures during security check"
                success = update_version_status(
                    version.versionId,
                    DocumentVersionStatus.SECURITY_FAILED,
                    quarantine_reason=reason,
                    worker_id=worker_id,
                )
                if success:
                    _inc_metric("security_failed")
                    logger.warning("Version %s failed transiently after max retries: %s", version.versionId, reason)
                return success
            _inc_metric("security_retry")
            delay = _security_retry_delay(current)
            logger.warning(
                "Version %s transient failure (attempt %s/%s, retry in ~%ds): %s",
                version.versionId, current + 1, max_retries, int(delay.total_seconds()), result.get("reason"),
            )
            return update_version_status_with_retry(
                version.versionId, DocumentVersionStatus.UPLOADED,
                current + 1, worker_id=worker_id,
                next_retry_at=datetime.now(UTC) + delay,
            )

        else:  # FAIL (deterministic policy/format violation)
            # These failures are deterministic: the same bytes will fail the same
            # check every time. Retrying cannot help, so quarantine immediately
            # with the specific reason.
            reason = result.get("reason") or result.get("details") or "Security check failed"
            success = update_version_status(
                version.versionId,
                DocumentVersionStatus.SECURITY_FAILED,
                quarantine_reason=reason,
                worker_id=worker_id,
                file_hash=result.get("sha256"),
            )
            if success:
                _inc_metric("security_failed")
                logger.warning("Version %s security failed: %s", version.versionId, reason)
            return success


def _next_idle_wait(idle_cycles: int) -> float:
    """Adaptive idle backoff: 1s, 2s, 4s, … capped at WORKER_POLL_INTERVAL,
    with jitter so workers do not poll in lockstep."""
    cap = max(1.0, float(settings.worker_poll_interval or 30))
    base = min(cap, float(2 ** min(max(idle_cycles, 0), 10)))
    return min(cap, base * random.uniform(0.75, 1.25))


def _security_retry_delay(retry_count: int) -> timedelta:
    """Equal-jitter exponential backoff for security requeues (mirrors the
    ingestion schedule in state_manager.py): base 30s doubling to a 1800s
    cap, half fixed + half uniform so workers that failed together do not
    retry in lockstep."""
    base = min(30.0 * (2 ** max(retry_count, 0)), 1800.0)
    return timedelta(seconds=base / 2 + random.uniform(0, base / 2))


def _requeue_after_exception(version, worker_id: str, exc: Exception) -> None:
    """Bounded, spaced requeue for unexpected per-version failures.

    Increments retry_count (the old code requeued without counting, which
    could hot-loop a poison version forever), dead-letters to
    SECURITY_FAILED once the retry budget is exhausted, and schedules the
    retry with jittered exponential backoff so a deterministic exception
    cannot burn the whole budget in one back-to-back burst of
    download + ClamAV cycles.
    """
    _inc_metric("security_exception")
    max_retries = int(getattr(settings, "security_max_retries", 5) or 5)
    current = int(getattr(version, "retry_count", 0) or 0)
    if current >= max_retries:
        update_version_status(
            version.versionId,
            DocumentVersionStatus.SECURITY_FAILED,
            quarantine_reason=f"Security processing error: {exc}",
            worker_id=worker_id,
        )
    else:
        update_version_status_with_retry(
            version.versionId,
            DocumentVersionStatus.UPLOADED,
            current + 1,
            worker_id=worker_id,
            next_retry_at=datetime.now(UTC) + _security_retry_delay(current),
        )


def _process_security_batch(versions, security_orchestrator, worker_id: str) -> None:
    workers = int(getattr(settings, "security_parallel_workers", 1) or 1)
    if workers > 1 and len(versions) > 1:
        # Versions are independent: downloads + native validators + ClamAV
        # waits overlap safely (per-task sessions/temp files/heartbeats).
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(process_version, v, security_orchestrator, worker_id): v
                for v in versions
            }
            for future, version in futures.items():
                try:
                    future.result()
                except Exception as exc:
                    logger.exception("Error processing version %s", getattr(version, "versionId", "?"))
                    _requeue_after_exception(version, worker_id, exc)
        return
    for version in versions:
        try:
            process_version(version, security_orchestrator, worker_id=worker_id)
        except Exception as exc:
            logger.exception("Error processing version %s", getattr(version, "versionId", "?"))
            _requeue_after_exception(version, worker_id, exc)


def _security_loop(security_orchestrator, stop_event: threading.Event, worker_id: str) -> None:
    idle_cycles = 0
    while not stop_event.is_set():
        try:
            versions = fetch_pending_versions(
                limit=settings.worker_batch_size, worker_id=worker_id,
            )
            if versions:
                idle_cycles = 0
                logger.info("Found %d pending versions to security check", len(versions))
                _process_security_batch(versions, security_orchestrator, worker_id)
                continue
        except KeyboardInterrupt:
            raise
        except Exception:
            _inc_metric("security_loop_errors")
            logger.exception("Security loop error")
        stop_event.wait(_next_idle_wait(idle_cycles))
        idle_cycles += 1


def _ingestion_loop(ingestion_pipeline, stop_event: threading.Event, worker_id: str) -> None:
    idle_cycles = 0
    while not stop_event.is_set():
        try:
            ingested = ingestion_pipeline.run_worker_once(
                worker_id=worker_id,
                batch_size=settings.worker_batch_size,
            )
            if ingested:
                _inc_metric("ingestion_completed", int(ingested))
                idle_cycles = 0
                continue
        except KeyboardInterrupt:
            raise
        except Exception:
            _inc_metric("ingestion_loop_errors")
            logger.exception("Ingestion loop error")
        stop_event.wait(_next_idle_wait(idle_cycles))
        idle_cycles += 1


def run_worker_loop(security_orchestrator: DocumentSecurityOrchestrator, ingestion_pipeline=None, stop_event=None):
    """Run the security stage (this thread) and ingestion stage (its own
    thread) concurrently — neither stage can starve the other.

    Lifecycle: uploaded -> (security) -> ingesting -> (ingestion pipeline)
    -> available + ingested_at. A version only becomes AVAILABLE after the
    ingestion pipeline has chunked, embedded and indexed it.
    Worker ids are stable for the life of the process (fencing + audit).
    """
    stop = stop_event or _STOP_EVENT
    security_worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
    ingestion_worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
    logger.info("Starting document service worker...")
    logger.info(
        "Poll interval cap: %ss, Batch size: %s, security worker: %s",
        settings.worker_poll_interval, settings.worker_batch_size, security_worker_id,
    )
    logger.info("Ingestion worker: %s", "enabled" if ingestion_pipeline else "disabled")

    ingestion_thread = None
    if ingestion_pipeline is not None:
        ingestion_thread = threading.Thread(
            target=_ingestion_loop,
            args=(ingestion_pipeline, stop, ingestion_worker_id),
            name="docusama-ingestion-loop",
            daemon=True,
        )
        ingestion_thread.start()

    try:
        _security_loop(security_orchestrator, stop, security_worker_id)
    except KeyboardInterrupt:
        logger.info("Worker interrupted, shutting down...")
    finally:
        stop.set()
        if ingestion_thread is not None:
            ingestion_thread.join(timeout=10)
            if ingestion_thread.is_alive():
                logger.warning(
                    "Ingestion thread did not drain within 10s of shutdown; "
                    "its in-flight lease will expire and be taken over",
                )


def build_embedding_provider():
    """Pick the embedding provider: remote (EMBEDDING_PROVIDER) or local.

    Returns (provider, label) or (None, None) when the local provider's deps
    are unavailable (pipeline then can't run - handled by the caller).
    Remote config errors RAISE (fail fast) - see remote_providers.build_remote_embedding_provider.
    """
    from document_service.embeddings.remote_providers import build_remote_embedding_provider

    remote = build_remote_embedding_provider()
    if remote is not None:
        return remote, type(remote).__name__
    from document_service.embeddings.base import SentenceTransformerProvider

    model_name = settings.ingestion_embedding_model or "sentence-transformers/all-MiniLM-L6-v2"
    provider = SentenceTransformerProvider(
        model_name=model_name,
        device=settings.ingestion_embedding_device or None,
    )
    return provider, model_name


def build_ingestion_pipeline():
    """Construct the ingestion pipeline with embeddings + vector store.

    Returns None when embedding deps are unavailable, so the worker can still
    run security checks without ingestion.
    """
    global _PIPELINE_READY
    try:
        from document_service.embeddings.embedding_manager import EmbeddingManager
        from document_service.ingestion.pipeline import IngestionPipeline
        from document_service.intelligence.routing.extraction_router import ExtractionRouter
        from document_service.intelligence.routing.ocr import build_fallback_processors
        from document_service.intelligence.routing.vision_providers import build_vision_provider
        from document_service.vector_store.repository import VectorRepository

        # Remote provider (EMBEDDING_PROVIDER set) or local SentenceTransformer.
        # A remote provider failure raises here: the embedding model defines the
        # vector space of everything in pgvector, so silent degradation to a
        # different provider would corrupt retrieval consistency.
        embedding_provider, embedding_label = build_embedding_provider()
        manager = EmbeddingManager(
            embedding_provider,
            max_workers=int(getattr(settings, "embedding_parallel_workers", 1) or 1),
        )
        repository = VectorRepository(expected_dimension=manager.dimension)

        # OCR -> VLM flow (never VLM-direct): both router processors are
        # tiered callables that run local OCR FIRST and invoke the VLM only
        # as an escalation on poor OCR output. build_vision_provider returns
        # None (and logs) when the VLM is disabled/misconfigured — OCR-only
        # tiered processors still work in that case.
        vision_provider = build_vision_provider()
        ocr_processor, vision_processor = build_fallback_processors(vision_provider, settings)
        router = (
            ExtractionRouter(
                ocr_processor=ocr_processor,
                vision_processor=vision_processor,
                vision_provider=vision_provider,
                parallel_workers=int(getattr(settings, "fallback_parallel_workers", 1) or 1),
                max_page_calls=(
                    int(settings.fallback_max_calls_per_document)
                    if getattr(settings, "fallback_max_calls_per_document", 0)
                    else None
                ),
            )
            if (ocr_processor is not None or vision_processor is not None)
            else None
        )
        logger.info(
            "Ingestion pipeline ready (embedding provider: %s, dimension: %d, "
            "OCR tier (configured): %s — the probe log above says whether "
            "the binary actually resolved; VLM escalation: %s)",
            embedding_label, manager.dimension,
            settings.ocr_provider or "disabled",
            vision_provider.model if vision_provider else "disabled",
        )
        _PIPELINE_READY = True
        return IngestionPipeline(
            embedding_manager=manager,
            vector_repository=repository,
            router=router,
        )
    except Exception:
        _PIPELINE_READY = False
        logger.exception(
            "Ingestion pipeline unavailable. Security checks will run, "
            "but versions will stay INGESTING until a worker with embeddings starts. "
            "This worker will report NOT READY.",
        )
        return None


def _install_signal_handlers() -> None:
    def _handle(signum, _frame):
        logger.info("Received signal %s; draining worker...", signum)
        _STOP_EVENT.set()

    try:
        signal.signal(signal.SIGTERM, _handle)
        signal.signal(signal.SIGINT, _handle)
    except (ValueError, OSError):
        # Not the main thread (embedding/tests) — signals unavailable.
        pass


def main():
    """Main entry point."""
    _install_signal_handlers()
    logger.info("=" * 50)
    logger.info("Document Service Background Task Starting")
    logger.info("=" * 50)

    # Initialize database
    logger.info("Initializing database...")
    init_db()
    logger.info("Database initialized")

    # Initialize security orchestrator. Env settings are wired through:
    # MAX_FILE_SIZE / MAX_PROCESSING_SIZE actually take effect here.
    logger.info("Initializing security orchestrator...")
    logger.info(
        "ClamAV: %s:%s, scan dir: %s",
        settings.clamav_host, settings.clamav_port, settings.security_scan_dir,
    )
    security_config = SecurityConfig(
        max_file_size=int(settings.max_file_size),
        max_processing_size=int(settings.max_processing_size),
    )
    clamav_scanner = ClamAVScanner(
        host=settings.clamav_host,
        port=settings.clamav_port,
        timeout=settings.clamav_timeout,
        shared_mount_host=settings.security_scan_dir,
        shared_mount_container=settings.clamav_shared_mount_container,
    )
    try:
        version = clamav_scanner.ensure_ready()
        logger.info("ClamAV ready (%s)", version)
    except Exception:
        # Fail-closed at scan time if antivirus_required; surface loudly now
        # (a common cause is the shared-mount path translation above).
        logger.exception(
            "ClamAV readiness probe FAILED — scans will quarantine until "
            "the daemon/shared mount is fixed",
        )
    security_orchestrator = DocumentSecurityOrchestrator(config=security_config, antivirus_scanner=clamav_scanner)
    logger.info("Security orchestrator initialized")

    _start_health_server()

    # Build the ingestion pipeline (parse -> profile -> chunk -> embed -> index).
    # May be None if embedding deps are missing; security checks still run
    # but the worker reports NOT READY (see _PIPELINE_READY).
    ingestion_pipeline = build_ingestion_pipeline()

    # Run both stages concurrently in their own loops/threads.
    run_worker_loop(security_orchestrator, ingestion_pipeline)

    logger.info("Document Service Background Task Stopped")


if __name__ == "__main__":
    main()