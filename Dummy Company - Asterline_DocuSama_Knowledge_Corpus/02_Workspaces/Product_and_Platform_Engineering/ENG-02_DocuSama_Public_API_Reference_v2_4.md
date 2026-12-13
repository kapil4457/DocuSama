# DocuSama Public API Reference v2.4

> ENG-02 | Owner: Developer Relations Lead | Effective 2026-04-15 | Asterline Systems, Inc. (synthetic corpus)

## DocuSama Public API Reference — v2.4

Base URL `https://api.docusama.example/v2`. All requests require `Authorization: Bearer <token>` with tenant scopes. Mutations require an `Idempotency-Key` header (UUID). Rate limit: **120 requests/minute per tenant** shared across endpoints; `429` responses include `Retry-After`. Every error is `{ "code": "...", "message": "...", "request_id": "..." }` — log the request_id when contacting support.

### Authentication and scopes

Create service accounts in the developer portal with the minimum scopes below. Access tokens live 15 minutes; use the refresh flow server-side only — never embed long-lived secrets in browser JavaScript or mobile apps. Rotate any secret immediately if it appears in a log, ticket, or repository (Security revokes within 30 minutes of confirmation, POL-02).

**Scopes**

|Scope|Grants|Typical holder|
|---|---|---|
|tenant:read|Read documents/conversations in scope|Read-only integrations, reporting tools|
|tenant:write|Upload versions, send webhooks tests|Ingestion pipelines|
|tenant:billing|Usage summaries (ENG-06 grain)|Finance reconciliation jobs|
|workspace:admin|Delete/export within a workspace|Tenant automation administrators only|

### Quickstart (curl)

- `curl -X POST https://api.docusama.example/v2/documents -H "Authorization: Bearer $TOKEN" -H "Idempotency-Key: $UUID" -F file=@contract.pdf -F workspace_id=$WS` → poll `GET /v2/documents/{id}` until `status=available` (backoff 2s→30s).
- Only poll on terminal failure codes; `security_failed` is terminal — do not retry the same bytes.
- Ask questions via the streaming messages endpoint and render citations from the final event, never from partial deltas.

### POST /v2/documents — Create document (first version)

Scope required: `tenant:write`. Success: 201 Created — document + version, status=pending.

**Parameters**

|Parameter|Location / type|Notes|
|---|---|---|
|file|binary, required|PDF/DOCX/PPTX/XLSX/CSV/PNG/HTML/MD/TXT; max 100 MB|
|workspace_id|uuid, optional|Omit for org-global (admin only)|
|Idempotency-Key header|string, required|Replay returns the original 201 response|

### POST /v2/documents/{id}/versions — Upload new version

Scope required: `tenant:write`. Success: 202 Accepted — processing.

**Parameters**

|Parameter|Location / type|Notes|
|---|---|---|
|file|binary, required|Supersedes only after reaching available|
|If-Match|etag, optional|Optimistic concurrency on latest version|

### GET /v2/documents/{id} — Get document

Scope required: `tenant:read`. Success: 200 — metadata + latest status.

**Parameters**

|Parameter|Location / type|Notes|
|---|---|---|
|include|query|versions,usage|

### GET /v2/workspaces/{id}/documents — List workspace documents

Scope required: `tenant:read`. Success: 200 — page of documents.

**Parameters**

|Parameter|Location / type|Notes|
|---|---|---|
|cursor|query|Opaque pagination cursor|
|includeGlobal|boolean|Also return org-global documents|

### POST /v2/conversations — Create conversation

Scope required: `tenant:read`. Success: 201 — conversation in resolved scope.

**Parameters**

|Parameter|Location / type|Notes|
|---|---|---|
|workspace_id|uuid/null|null = org-global scope only|
|document_ids|uuid[]|Optional narrowing; validated against scope|

### POST /v2/conversations/{id}/messages — Ask a question (streaming)

Scope required: `tenant:read`. Success: 200 text/event-stream — validated citations only.

**Parameters**

|Parameter|Location / type|Notes|
|---|---|---|
|content|string, required|Question text; treated as untrusted|
|stream|boolean|true = SSE deltas + final citations|

### GET /v2/documents/{id}/download — Download source file

Scope required: `tenant:read + audit`. Success: 302 — 10-minute signed URL.

**Parameters**

|Parameter|Location / type|Notes|
|---|---|---|
|version_id|query, optional|Defaults to latest available|

### DELETE /v2/documents/{id} — Delete document

Scope required: `workspace:admin`. Success: 202 — deletion job accepted.

**Parameters**

|Parameter|Location / type|Notes|
|---|---|---|
|reason|body, optional|Recorded in audit log; legal hold blocks|

### GET /v2/usage — Usage summary

Scope required: `tenant:billing`. Success: 200 — pages/queries/errors by integrity-correct grain.

**Parameters**

|Parameter|Location / type|Notes|
|---|---|---|
|from,to|dates|Metering window, max 92 days|

### POST /v2/webhooks/test — Webhook test event

Scope required: `tenant:write`. Success: 202 — delivery attempted with retry schedule.

**Parameters**

|Parameter|Location / type|Notes|
|---|---|---|
|url|https|Must be HTTPS; signature in X-DocuSama-Signature|

### Processing status lifecycle

**Status values**

|Status|Meaning|Client action|
|---|---|---|
|pending|Stored, awaiting validation|Poll with backoff|
|security|Malware/MIME validation running|Poll; do not re-upload|
|processing|Extraction/chunking/embedding/indexing|Poll; report request_id if > 30 min|
|available|Retrieval-ready; latest available wins|Stop polling|
|security_failed|Quarantined (infected/malformed/indeterminate)|Fix file; new upload required|

### Errors and retry guidance

**Common error codes**

|HTTP|code|Meaning / retry?|
|---|---|---|
|400|validation_error|Malformed request — fix, do not retry unchanged|
|401|unauthenticated|Token missing/expired — refresh once|
|403|forbidden_scope|Valid token, insufficient tenant scope — never retry|
|404|document_not_found|Outside your scope (existence is not disclosed)|
|409|version_conflict|If-Match etag stale — refetch and retry|
|413|payload_too_large|>100 MB per file or >500 MB per request|
|415|unsupported_media_type|Content-based type rejected|
|429|rate_limited|Honor Retry-After with jittered backoff|
|503|provider_unavailable|Transient — retry with backoff, max 5 attempts|

### Webhooks

Events: `document.available`, `document.security_failed`, `document.deleted`, `usage.threshold_warning`. Deliveries are HMAC-SHA256 signed (`X-DocuSama-Signature: sha256=...`) over the raw body with event id in `X-DocuSama-Id`. Retries at 1, 5, 15, and 60 minutes; deduplicate on event id before mutating downstream state. Endpoints must respond 2xx within 10 seconds.

### Changelog

- **v2.4 (2026-03):** usage summary grain corrected to unique document versions; `includeGlobal` honored on workspace listing.
- **v2.3 (2026-01):** streaming citation events finalized; partial citations are never authoritative.
- **v2.2 (2025-10):** idempotency keys required on mutating calls; deprecated keyless uploads return 400.
- **v2.1 (2025-07):** signed webhooks GA; unsigned deliveries deprecated.
- **v2.0 (2025-03):** breaking — workspace scoping enforced server-side on every endpoint.

_Owner: Developer Relations Lead. Sample clients: portal (Python/Node). Deprecations announced 90 days ahead._
