from uuid import UUID
from pydantic import BaseModel, Field

# S3 multipart caps (the storage layer enforces at most 10,000 parts per
# upload); the DTO mirrors that bound so a client cannot submit an
# unbounded parts list for the completion call to chew through (audit
# §5A: request collections must be capped at the DTO boundary).
MAX_UPLOAD_PARTS = 10_000


class UploadedPart(BaseModel):
    partNumber: int = Field(..., ge=1, le=10000, description="1-based part number")
    etag: str = Field(
        ...,
        min_length=1,
        max_length=512,
        description="ETag returned by storage for this part",
    )


class CompleteUploadRequest(BaseModel):
    uploadId: str = Field(
        ...,
        min_length=1,
        max_length=512,
        description="Multipart upload id returned at registration",
    )
    parts: list[UploadedPart] = Field(
        ...,
        min_length=1,
        max_length=MAX_UPLOAD_PARTS,
        description="ETags for each uploaded part",
    )
    hash: str | None = Field(
        None,
        min_length=1,
        max_length=128,
        description="SHA-256 hex digest of the full file, computed by the uploading client",
    )
