# DocuSama Document Service — Ingestion Worker Guide

The document service is the **independent background worker** that turns uploaded
files into searchable vector chunks. It runs as its own process with its own
virtualenv, shares the backend's PostgreSQL/pgvector database and S3-compatible
object store, and **never imports backend code and never calls the backend** —
lease-claimed SQL state transitions are the entire contract. This guide is
self-sufficient for worker work; start at the
[root README](../README.md) for the whole system. For every decision point in
extreme detail, see [PIPELINE_FLOW.md](PIPELINE_FLOW.md).

| Fact | Value |
|---|---|
| Runtime | Python ≥ 3.11 (`pyproject.toml`; CI uses 3.12), dependencies in `requirements.txt` (kept in sync with `pyproject.toml`) |
| Entry point | `main.py` → `main()` (two-stage worker loop; optional stdlib health server) |
| Standalone mode | `python -m document_service.ingestion.pipeline` (ingestion only, same pipeline factory) |
| Extraction | Docling **2.151.1 pinned** (`+RapidOCR`, TableFormer) as primary parser |
| Embeddings | Remote providers (e.g. Nebius/OpenAI-compatible) or local SentenceTransformers; default model `Qwen/Qwen3-Embedding-8B`, dimension **4096** |
| Config | Own `.env` from `.env.example`, typed via pydantic-settings (`config.py`) |

## Contents

- [1. Quickstart](#1-quickstart)
- [2. Two-stage pipeline](#2-two-stage-pipeline)
- [3. Lifecycle and leases](#3-lifecycle-and-leases)
- [4. Security stage](#4-security-stage)
- [5. Ingestion stage](#5-ingestion-stage)
- [6. Credits, metrics, and artifacts](#6-credits-metrics-and-artifacts)
- [7. Configuration reference](#7-configuration-reference)
- [8. Health server and scaling](#8-health-server-and-scaling)
- [9. Repository map](#9-repository-map)
- [10. Privacy policy for the vision fallback](#10-privacy-policy-for-the-vision-fallback)
- [11. Tests](#11-tests)
- [12. Troubleshooting](#12-troubleshooting)

---

## 1. Quickstart

**Prerequisites:** PostgreSQL with pgvector (the same database the backend uses);
an S3-compatible bucket; a running **ClamAV daemon** (default `127.0.0.1:3310`)
that can see the `SECURITY_SCAN_DIR` staging directory — in the usual Docker
setup this is a shared volume also mounted into the ClamAV container at
`CLAMAV_SHARED_MOUNT_CONTAINER` (`/shared` by default); (optional) Tesseract
for local OCR and a vision provider key for VLM escalation.

```bash
# From the REPO ROOT (the parent of document_service/ — absolute
# document_service.* imports resolve from there):
cp document_service/.env.example document_service/.env   # DATABASE_URL, R2_*, EMBEDDING_*, CLAMAV_*
cd document_service
pip install -r requirements.txt
# Either invocation works (main.py bootstraps the repo root onto sys.path
# when run as a script):
python main.py                                  # …/document_service$ python main.py
python -m document_service.main                 # repo root$
```

> The process first runs a ClamAV readiness probe. Security still runs if the
> probe fails (scans then quarantine fail-closed when antivirus is required) —
> fix the daemon/shared-mount path, don't ignore the log line. If embeddings
> fail to build at boot, the worker degrades to **security-only mode**: versions
> pass security and wait in `ingesting` until a correctly configured worker
> starts (`/readyz` reporting reflects this).

---

## 2. Two-stage pipeline

```mermaid
%%{init: {"theme":"base","themeVariables":{"primaryColor":"#f8fafc","primaryTextColor":"#0f172a","primaryBorderColor":"#94a3b8","lineColor":"#64748b","clusterBkg":"#f8fafc","clusterBorder":"#cbd5e1","fontSize":"13px"}}}%%
flowchart TB
    classDef decision fill:#eff6ff,stroke:#2563eb,stroke-width:1.5px,color:#1e3a8a;
    classDef failure fill:#fef2f2,stroke:#dc2626,stroke-width:1.5px,color:#7f1d1d;
    classDef store fill:#faf5ff,stroke:#7c3aed,stroke-width:1.5px,color:#4c1d95;
    classDef done fill:#f0fdf4,stroke:#16a34a,stroke-width:1.5px,color:#14532d;
    subgraph s1["Stage 1 — Security loop (own thread)"]
        direction TB
        C1["claim uploaded / security_pending<br/>security lease + worker fencing"] --> DL["stage file → SECURITY_SCAN_DIR<br/>download from object storage"]
        DL --> VC{"per-format validator<br/>+ ClamAV scan"}
        VC -- PASS --> OK1["status → ingesting<br/>object stays in unprocessed/"]
        VC -- "FAIL / QUARANTINE" --> BAD1["status → security_failed<br/>object → quarantined/"]
        VC -- "transient download error" --> RETRY1["back to uploaded<br/>(retry_count+1, jittered backoff)"]
    end
    subgraph s2["Stage 2 — Ingestion loop"]
        direction TB
        C2["claim ingesting (next-retry ≤ now,<br/>lease expired) · bounded retries"] --> PROF["profile + classify pages<br/>(visual / manual / digital)"]
        PROF --> EX["Docling primary parse → CanonicalDocument<br/>tiered fallback: local OCR first,<br/>VLM escalation only on poor OCR"]
        EX --> CH["structural chunker<br/>tables INLINE in reading order"]
        CH --> MIN{"chunk ≥ MIN_CHUNK_CHARS<br/>(default 80)?"}
        MIN -- no --> DROP["dropped as noise<br/>(counted in metrics)"]
        MIN -- yes --> RED["PII redaction + secrets scan"]
        RED --> EMB["embed chunks<br/>(remote or local provider)"]
        EMB --> IDX["upsert document_chunks (tenant-scoped)<br/>write extraction_metrics"]
        IDX --> ZERO{"chunks_indexed > 0?"}
        ZERO -- no --> PF["processing_failed (retryable)"]
        ZERO -- yes --> AV["status → available<br/>+ ingestion credit ledger row"]
    end
    OK1 --> C2
    PF -. lease expiry / backoff .-> C2
    class VC,MIN,ZERO decision;
    class BAD1,RETRY1,PF failure;
    class OK1,IDX store;
    class AV done;
```

The two stages run in **separate threads** (`run_worker_loop`): the security
loop and the ingestion loop each drain their own claim queue with adaptive
idle polling, so a security backlog can never starve ingestion (and vice
versa). Full decision-point map:
[PIPELINE_FLOW.md](PIPELINE_FLOW.md).

---

## 3. Lifecycle and leases

Statuses (`document_service/models/document.py`, mirrored in the backend):
`pending` (multipart upload still in flight — deliberately **not** claimed),
`uploaded` (claimable; fresh uploads and retries), `security_pending`
(crash-recovery leftover), `security_running`, `security_failed`, `ingesting`,
`processing_failed`, `available`, `quarantined`, `aborted`.

- **Atomic claims:** `FOR UPDATE SKIP LOCKED` + lease expiry + worker-id fencing
  (`security_worker_id` / `ingestion_worker_id`). A crashed worker's lease
  expires and the version returns to the claimable pool — safe to run many
  `main.py` processes (size DB pools per process: `DB_POOL_SIZE` 5 +
  `DB_MAX_OVERFLOW` 10 by default).
- **Retries:** ingestion retries with exponential backoff
  (`ingestion_next_retry_at`), bounded attempts, then dead-lettered
  (`ingestion_dead_lettered_at`; the object then moves to `quarantined/`).
  Security retries are bounded by `SECURITY_MAX_RETRIES` (default 5) with
  equal-jitter exponential backoff (`security_next_retry_at`); interrupted
  claims (crashed workers, expired leases) count toward the same budget and
  dead-letter once it is exhausted. A per-job lease-renewal cap
  (`SECURITY_JOB_TIMEOUT_SECONDS`, default 1800; 0 disables) stops a hung
  scan from holding its lease forever.
- **Object prefixes mirror status groups:** `unprocessed/` (uploaded /
  security_* / ingesting), `quarantined/` (security_failed /
  processing_failed), `safe/` (available).
- **Completion policy:** `available` **only** when `chunks_indexed > 0`.
  Zero-chunk extractions become retryable `processing_failed`; an empty
  re-ingestion can never destroy an existing searchable representation
  (`upsert_chunks` refuses to delete on zero rows).

---

## 4. Security stage

`security/orchestrator.py` runs, in order: file sanity (exists, regular, >0
bytes) → MIME resolution → **per-format validator** (`VALIDATOR_MAP` covers
pdf/docx/xlsx/pptx, OLE doc/xls/ppt, csv/txt/md/html/png; unexpected validator
exceptions quarantine) → **ClamAV scan** unless antivirus is disabled
(disabled-but-required, unconfigured-but-required, scan errors, and unknown
statuses all quarantine — fail-closed). Size guardrails come from
`MAX_FILE_SIZE` / `MAX_PROCESSING_SIZE` (both default 50 MiB in `config.py`).

Supported media types (9, `MediaType`): `pdf, docx, txt, md, png, html, csv,
xlsx, pptx` — with canonical MIME type + staging extension from one map in
`main.py` so the two can never disagree.

---

## 5. Ingestion stage

`ingestion/pipeline.py` (+ `state_manager.py`): profile the document → classify
pages → extract → canonicalize → chunk → redact → embed → index.

**Extraction engines**

| Engine | Used for | Notes |
|---|---|---|
| Docling (RapidOCR + TableFormer) | Primary parse of PDFs/images | Always runs first |
| TextParser / CSVParser | `.txt` exact-content path (and CSV rows as fallback); `.md` uses Docling with TextParser as a zero-text fallback/audit only | Deterministic, no model |
| Local OCR (Tesseract, `OCR_PROVIDER=tesseract\|auto`, anything else disables) | Scanned pages first | Escalation judged on `OCR_MIN_CHARS` (40) / `OCR_MIN_ALPHA_RATIO` (0.55) |
| Remote VLM (Nebius `google/gemma-3-27b-it` default, `FALLBACK_PROVIDER`) | Pages whose OCR output is poor (`OCR_RETRY` / `VISION_REVIEW`) | **OCR-first, VLM escalation only — never VLM-direct**; opt-in, pluggable via provider registry |
| Embedding provider | Chunk vectors | `EMBEDDING_PROVIDER` selects remote vs local (`INGESTION_EMBEDDING_MODEL`, default `sentence-transformers/all-MiniLM-L6-v2`) |

Page classifier (`intelligence/classification/`): pages are routed as
NORMAL / OCR_RETRY / VISION_REVIEW / MANUAL_REVIEW using thresholds shared with
the profiler (`CLASSIFIER_MIN_TEXT_CHARS` 40, `CLASSIFIER_VISUAL_TEXT_THRESHOLD`
150, `CLASSIFIER_PICTURE_THRESHOLD` 2). Flagged pages that cannot be processed
(fallback disabled/unconfigured) become **review actions**, not silent drops.

**Chunking** (`chunking/`): structural chunker over the canonical document;
tables are chunked **inline in reading order** (not text-then-tables), multi-row
headers merge correctly, and a short lead-in paragraph directly before a table
merges into the table chunk instead of dying at the noise floor. Chunks shorter
than `MIN_CHUNK_CHARS` (default **80** — keep in sync with backend
`RAG_MIN_CHUNK_CHARS`) are dropped and counted: ultra-short fragments embed
near-identically to everything and would crowd the backend's top-k. PII
redaction + secrets scanning run on canonical text before embedding
(`preprocessing/`), provenance is tracked per chunk (`source_engine`) and per
document (`extraction_metrics`).

---

## 6. Credits, metrics, and artifacts

- **Ingestion credits** (`credits.py`): after *successful* ingestion only, one
  `ai_credit_usage` row (`task=ingestion`, attributed to the uploader =
  `document_versions.createdBy`) via **raw SQL** against the shared schema — the
  worker never imports backend code. Prices are read from the shared
  `ai_model_catalog` (joined to `ai_gateway_registry`, TTL-cached 60s) with
  conservative hardcoded fallbacks ($0.50/$1.50 per 1M) only when the catalog is
  unreachable. Billing after success means retries/lost leases never double-charge.
- **Metrics:** completion writes `document_versions.extraction_metrics` (JSONB):
  engines used, per-call VLM tokens, embedding tokens.
- **Derived artifacts:** each ingested version writes `canonical_document.json`
  and `ingestion_summary.json` (plus exported page/picture images) under
  `derived/<version_id>/` (root overridable via `DERIVED_ROOT`); the two JSON
  reports are also mirrored best-effort to `derived/<version_id>/` in object
  storage so ephemeral workers don't strand them. Images stay local-only.
  Expired artifact directories are swept at worker boot
  (`DERIVED_RETENTION_DAYS`, default 7; 0 disables the sweep).
- **Review queue:** router findings (vision-review pending, classification
  issues, processor-not-configured, …) persist to `document_review_actions` and
  surface in the UI (document row → "Ingestion review actions") for org admins
  to resolve/dismiss (`pending → resolved|dismissed`).

---

## 7. Configuration reference

Authoritative list with comments: [`.env.example`](.env.example). Settings are
typed pydantic fields in `config.py` (field name ↔ upper-case env var); defaults
below are the code defaults.

| Group | Variables (default) | Notes |
|---|---|---|
| Database | `DATABASE_URL` (`postgresql+psycopg2://postgres@localhost:5433/docusama` in code — set it explicitly), `DB_POOL_SIZE` (5), `DB_MAX_OVERFLOW` (10), `DB_POOL_TIMEOUT` (30) | `init_db()` = `create_all()` + idempotent column migrations (`database.py`); beyond column adds, use a real migration tool |
| Worker | `WORKER_POLL_INTERVAL` (30s idle cap), `WORKER_BATCH_SIZE` (10), `INGESTION_BATCH_SIZE` (3), `INGESTION_POLL_INTERVAL` (10), `HEALTH_PORT` (0 = disabled) | |
| Security | `MAX_FILE_SIZE` / `MAX_PROCESSING_SIZE` (50 MiB), `SECURITY_MAX_RETRIES` (5), `SECURITY_PARALLEL_WORKERS` (4), `SECURITY_JOB_TIMEOUT_SECONDS` (1800), `CLAMAV_HOST` (127.0.0.1), `CLAMAV_PORT` (3310), `CLAMAV_TIMEOUT` (120), `SECURITY_SCAN_DIR`, `CLAMAV_SHARED_MOUNT_CONTAINER` (`/shared`) | Scan dir must be the host path of the volume mounted into ClamAV |
| OCR/classifier | `OCR_PROVIDER` (`tesseract`; `auto` also accepted; any other value disables the OCR tier), `TESSERACT_CMD`, `OCR_ESCALATE_TO_VLM` (true), `OCR_MIN_CHARS` (40), `OCR_MIN_ALPHA_RATIO` (0.55), `CLASSIFIER_*` thresholds | |
| Embeddings | `EMBEDDING_PROVIDER` (empty = local), `EMBEDDING_MODEL` (`Qwen/Qwen3-Embedding-8B`), `EMBEDDING_DIMENSIONS` (0 = native), `EMBEDDING_TIMEOUT` (120), `EMBEDDING_PARALLEL_WORKERS` (4), `VECTOR_DIMENSION` (4096), `INGESTION_EMBEDDING_MODEL`, `INGESTION_EMBEDDING_DEVICE` | **Dimension must match the `document_chunks.embedding` column and the backend** — mismatch fails pipeline build at boot (fail-fast) |
| VLM fallback | `FALLBACK_PROVIDER` (empty = disabled), `FALLBACK_TIMEOUT` (120), `FALLBACK_MAX_TOKENS` (2048), `FALLBACK_PARALLEL_WORKERS` (4), `FALLBACK_MAX_CALLS_PER_DOCUMENT` (200; 0 = unlimited), `FALLBACK_MAX_IMAGE_DIMENSION` (2000), `NEBIUS_API_KEY/BASE_URL/VISION_MODEL` | Unknown provider with missing key degrades to manual-review actions |
| Chunking | `MIN_CHUNK_CHARS` (80) | Keep in sync with backend `RAG_MIN_CHUNK_CHARS` |
| Storage | `R2_ACCOUNT_ID/ACCESS_KEY_ID/SECRET_ACCESS_KEY/BUCKET_NAME/ENDPOINT` | Same bucket/prefixes as backend |
| Runtime | `LOG_LEVEL` (INFO), `DERIVED_ROOT`, `DERIVED_RETENTION_DAYS` (7; 0 = never sweep) | |

---

## 8. Health server and scaling

With `HEALTH_PORT > 0`, a stdlib-only HTTP server exposes:

| Endpoint | Meaning |
|---|---|
| `GET /healthz` | 200 `{"status":"ok"}` while running, 503 once stopping |
| `GET /readyz` | 200 only when DB answers `SELECT 1` **and** an ingestion pipeline was built successfully (security-only mode is **not** ready) |
| `GET /metrics` | Prometheus-text counters (`docusama_*`): claims, scans, ingestions, failures, drops |

Scale out by running multiple processes — claims are `SKIP LOCKED`-safe with
lease fencing. Shrink `DB_POOL_SIZE`/`DB_MAX_OVERFLOW` per process as count grows.
Graceful drain on SIGTERM/SIGINT via a stop event polled by both loops.

---

## 9. Repository map

```text
document_service/
├── main.py               Entry: security orchestrator + pipeline factory + worker loop + health server
├── config.py             Typed settings (pydantic-settings)
├── database.py           Engine/sessions, init_db() + idempotent column migrations
├── credits.py            Ingestion ledger writes (raw SQL; shared schema is the contract)
├── PIPELINE_FLOW.md      Complete decision-point flow reference (Mermaid)
├── e2e_flow_test.py      Manual live test: real DB + R2 + ClamAV (not in CI)
├── models/               Document / DocumentVersion / review-action models (worker copies)
├── security/             orchestrator + validators/ + scanners/ (ClamAV)
├── ingestion/            pipeline.py (orchestration) + state_manager.py (leases/retries)
├── intelligence/
│   ├── extraction/       docling_parser, text/csv parsers, image processor
│   ├── classification/   page_classifier (NORMAL/OCR_RETRY/VISION_REVIEW/MANUAL_REVIEW)
│   ├── routing/          extraction_router + pluggable VLM providers
│   ├── profiling/        document / PDF profilers
│   └── canonical/        CanonicalDocument model (elements, tables, provenance)
├── preprocessing/        normalizer, PII detector, secrets scanner, quality checker
├── chunking/             base + structural + tabular chunkers
├── embeddings/           base + manager + remote_providers (+ local SentenceTransformer)
├── vector_store/         pgvector repository (tenant-scoped upsert/search helpers)
├── utils/                object_storage.py (R2/S3 helpers)
├── tests/                DB-free unit tests (see Section 11)
└── test_assets/          make_complex_pdf.py (10-page PDF hitting every extraction path)
```

---

## 10. Privacy policy for the vision fallback

The OCR/VLM fallback provider (when configured via `FALLBACK_PROVIDER`) processes
**page images before** the PII/secrets scanners run on extracted text. Images are
sent to the external vision API as-is, so any PII or secrets visible in a page
image are transmitted to that provider and covered only by its data policy — the
scanner redaction applies to extracted text only. The fallback is opt-in (empty
provider = disabled). For strict-privacy deployments, leave `FALLBACK_PROVIDER`
unset or route it to a self-hosted VLM.

---

## 11. Tests

```bash
# Deterministic, DB-free unit tests — MUST run from the repo root (top-level dir on sys.path):
python -m unittest discover -s document_service/tests -t . -v
# Manual live end-to-end (real DB + R2 + ClamAV): clean file → ingesting; EICAR → security_failed/quarantined
cd document_service && python e2e_flow_test.py   # needs live DB + R2 + ClamAV; see file header
```

| File | Covers (62 tests) |
|---|---|
| `tests/test_audit_fixes.py` (54) | Audit-fix regressions across claiming, retries, backoff, redaction (incl. artifacts + filenames), validator bypasses, credits paths |
| `tests/test_canonical_scanning.py` (3) | Canonical PII/secret scanning incl. `original_text` handling |
| `tests/test_chunk_ordering.py` (5) | Inline table ordering, header merges, lead-in merging, noise floor |

Both suites run in CI (`.github/workflows/tests.yml`, job `document-service`,
Python 3.12). Test-asset generator: `test_assets/make_complex_pdf.py` builds a
10-page PDF exercising text, tables, OCR, VLM, diagrams, and cross-page tables.

---

## 12. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Worker reports NOT READY / versions stuck in `ingesting` | Pipeline build failed at boot (unknown embedding provider, missing key, dimension mismatch) → security-only mode. Fix `EMBEDDING_*`/`VECTOR_DIMENSION`; watch boot logs, check `/readyz` |
| Everything quarantines | ClamAV unreachable or shared-mount path translation wrong (`SECURITY_SCAN_DIR` vs `CLAMAV_SHARED_MOUNT_CONTAINER`) — the boot readiness probe logs the detail; fix the daemon/mount |
| `available` never reached, `processing_failed` loops | Zero chunks or extraction/embedding errors — fix fallback/OCR config and let lease retry re-ingest; check `extraction_metrics` + review actions |
| Retrieved answers miss table content | Chunks below `MIN_CHUNK_CHARS` dropped by design, or table read as image — check classifier routing and `source_engine` on chunks |
| Dimension error only at query time (backend) | Same dimension, different model — vectors are incompatible even at 4096 dims; re-ingest under one model (see backend migration runbook) |
| DB pool exhaustion with many workers | Per-process pools multiply — lower `DB_POOL_SIZE`/`DB_MAX_OVERFLOW` per process |

System context: [root README](../README.md) · Decision map:
[PIPELINE_FLOW.md](PIPELINE_FLOW.md) · API:
[backend README](../backend/README.md)
