"""Object storage utilities for R2."""

import logging
import re

import boto3
from botocore.client import Config
from botocore.exceptions import BotoCoreError, ClientError
from document_service.config import get_settings

logger = logging.getLogger("document-service.object-storage")
settings = get_settings()

ACCOUNT_ID = settings.r2_account_id
ACCESS_KEY = settings.r2_access_key_id
SECRET_KEY = settings.r2_secret_access_key
BUCKET_NAME = settings.r2_bucket_name

ENDPOINT = settings.r2_endpoint or f"https://{ACCOUNT_ID}.r2.cloudflarestorage.com"
REGION = "auto"
PRESIGN_EXPIRY_SECONDS = 3600

if not ACCOUNT_ID:
    logger.warning("R2_ACCOUNT_ID not configured")

if not ACCESS_KEY or not SECRET_KEY:
    logger.warning("R2 credentials not configured")

if not BUCKET_NAME:
    logger.warning("R2 bucket name not configured")

# Lazily constructed on first use (a boto3 client built at import time with
# empty credentials produced a malformed endpoint that only failed far from
# the cause). A boto3 client is safe to share across threads for I/O calls.
s3_client = None


def _get_client():
    global s3_client
    if s3_client is None:
        current = get_settings()
        endpoint = current.r2_endpoint or f"https://{current.r2_account_id}.r2.cloudflarestorage.com"
        s3_client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=current.r2_access_key_id or None,
            aws_secret_access_key=current.r2_secret_access_key or None,
            region_name=REGION,
            config=Config(
                signature_version="s3v4",
                connect_timeout=10,
                read_timeout=120,
                retries={"max_attempts": 4, "mode": "standard"},
            ),
        )
    return s3_client


def _bucket() -> str:
    return get_settings().r2_bucket_name or BUCKET_NAME


def upload_object(object_key: str, body: bytes, content_type: str = "application/json") -> bool:
    """PUT a small object (derived artifacts) into R2. Best-effort: failures
    are logged and return False — a failed artifact upload must not fail the
    ingestion job itself (local copies remain)."""
    try:
        _get_client().put_object(Bucket=_bucket(), Key=object_key, Body=body, ContentType=content_type)
        return True
    except (ClientError, BotoCoreError):
        logger.exception("Failed to upload object %s", object_key)
        return False


def get_storage_folder(status: str) -> str:
    """Map document version status to storage folder.

    Unknown statuses raise instead of silently defaulting: a typo'd status
    must surface as an error, not become a wrong-folder object write that
    only surfaces later as a missing object.
    """
    mapping = {
        "pending": "pending",               # Temporary uploads in progress
        "uploaded": "unprocessed",          # Upload complete, awaiting security scan
        "security_pending": "unprocessed", # Queued for security checks
        "security_running": "unprocessed",  # Security checks in progress
        "security_failed": "quarantined",   # Security failed
        "processing_failed": "quarantined", # Processing failed
        "ingesting": "unprocessed",
        "available": "safe",                # Security passed, ready for use
        "quarantined": "quarantined",       # Security failed (legacy)
        "aborted": "unprocessed",
    }
    folder = mapping.get(status)
    if folder is None:
        raise ValueError(f"Unknown document version status: {status!r}")
    return folder


def _validate_key_segment(name: str, value: str) -> str:
    segment = str(value or "").strip()
    if not segment or "/" in segment or "\\" in segment or segment in (".", ".."):
        raise ValueError(f"Invalid {name} for object key: {value!r}")
    return segment


def build_object_key(org_id: str, document_id: str, version_id: str, status: str) -> str:
    """Build object key with status-based folder prefix."""
    folder = get_storage_folder(_validate_key_segment("status", status))
    return "/".join([
        folder,
        _validate_key_segment("org_id", org_id),
        _validate_key_segment("document_id", document_id),
        _validate_key_segment("version_id", version_id),
    ])


def move_object(source_key: str, destination_key: str) -> None:
    """Move an object from source_key to destination_key via copy + verify + delete.
    R2 doesn't have a native move, so we copy then delete source. The copy is
    verified (size) before the source is deleted so a truncated copy can never
    replace the only good object."""
    client = _get_client()
    bucket = _bucket()
    try:
        source_head = client.head_object(Bucket=bucket, Key=source_key)
        copy_source = {"Bucket": bucket, "Key": source_key}
        client.copy(copy_source, bucket, destination_key)
        dest_head = client.head_object(Bucket=bucket, Key=destination_key)
        expected = source_head.get("ContentLength")
        if expected is not None and dest_head.get("ContentLength") != expected:
            raise RuntimeError(
                f"Verify failed moving {source_key} -> {destination_key}: "
                f"size {dest_head.get('ContentLength')} != {expected}"
            )
        client.delete_object(Bucket=bucket, Key=source_key)
        logger.info(
            "Object moved",
            extra={"extra_data": {"sourceKey": source_key, "destinationKey": destination_key}},
        )
    except Exception:
        logger.error(
            "Failed to move object",
            extra={"extra_data": {"sourceKey": source_key, "destinationKey": destination_key}},
            exc_info=True,
        )
        raise


def download_url(object_key: str, filename: str) -> str:
    """Generate presigned URL for downloading an object."""
    safe_filename = re.sub(r'["\\\r\n]', "_", str(filename or "download")).replace("/", "_")
    return _get_client().generate_presigned_url(
        ClientMethod="get_object",
        Params={
            "Bucket": _bucket(),
            "Key": object_key,
            "ResponseContentDisposition": f'attachment; filename="{safe_filename}"',
        },
        ExpiresIn=PRESIGN_EXPIRY_SECONDS,
    )


def get_object(object_key: str, local_path: str) -> bool:
    """Download object directly to local path."""
    try:
        _get_client().download_file(_bucket(), object_key, local_path)
        logger.info("Downloaded %s to %s", object_key, local_path)
        return True
    except (ClientError, BotoCoreError) as e:
        logger.error("Failed to download %s: %s", object_key, e)
        return False


def object_exists(object_key: str) -> bool | None:
    """Definite existence check: True = exists, False = definitely absent
    (404/NoSuchKey), None = unknown (transient/network error — caller should
    fall through to its normal retry path rather than failing permanently).
    """
    try:
        _get_client().head_object(Bucket=_bucket(), Key=object_key)
        return True
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code in ("404", "NoSuchKey", "NotFound"):
            return False
        logger.warning("object_exists inconclusive for %s (%s)", object_key, code)
        return None
    except BotoCoreError as exc:
        logger.warning("object_exists inconclusive for %s (%s)", object_key, exc)
        return None


def head_object(object_key: str) -> dict | None:
    """Get object metadata."""
    try:
        return _get_client().head_object(Bucket=_bucket(), Key=object_key)
    except (ClientError, BotoCoreError):
        return None


def delete_object(object_key: str) -> bool:
    """Delete object from R2."""
    try:
        _get_client().delete_object(Bucket=_bucket(), Key=object_key)
        logger.info("Deleted %s", object_key)
        return True
    except (ClientError, BotoCoreError) as e:
        logger.error("Failed to delete %s: %s", object_key, e)
        return False
