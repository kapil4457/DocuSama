# DocuSama — Platform Guide

DocuSama is a **multi-tenant document intelligence platform**. Organizations upload
documents; an independent worker virus-scans, extracts, chunks, embeds, and indexes
them; and an AI chat layer answers questions **grounded in those documents** — with
tenant-scoped retrieval, validated citations, guardrails, metered AI credits, and an
evaluation harness that measures answer quality end to end.

This root guide is the **map of the whole system**: how the four runnable components
fit together, how a document becomes answerable, and how a question becomes an
answer. Each component has its own self-sufficient guide — follow the links in
[Section 10](#10-documentation-index) for depth.

| Fact | Value |
|---|---|
| Runnable components | 4 — `backend/`, `document_service/`, `frontend/`, `evaluation/` |
| Shared infrastructure | PostgreSQL with pgvector (one database), one S3-compatible object store (Cloudflare R2, MinIO, or any S3 endpoint) |
| Backend runtime | Python ≥ 3.14, FastAPI (see `backend/pyproject.toml`, `backend/.python-version`) |
| Frontend runtime | Node.js, Next.js 16.4.6 / React 19.3.0 (see `frontend/package.json`) |
| Worker runtime | Python ≥ 3.11 (CI uses 3.12), Docling 2.151.1 pinned (see `document_service/pyproject.toml`) |
| Evaluation runtime | Python ≥ 3.12 (see `evaluation/pyproject.toml`) |

> **The one boundary rule that explains everything else:** the services **never
> import each other's code**. They share a database schema and an HTTP API — those
> are the only contracts. The backend never calls the worker; the worker never calls
> the backend; the evaluation harness talks to the backend like a real client and
> reads the database read-only.

## Contents

- [1. What DocuSama is — and is not](#1-what-docusama-is--and-is-not)
- [2. System map](#2-system-map)
- [3. Repository map](#3-repository-map)
- [4. End-to-end flow: upload to answer](#4-end-to-end-flow-upload-to-answer)
- [5. How an answer is produced](#5-how-an-answer-is-produced)
- [6. Tenancy, roles, and security model](#6-tenancy-roles-and-security-model)
- [7. Configuration at a glance](#7-configuration-at-a-glance)
- [8. Quickstart](#8-quickstart)
- [9. Testing and CI](#9-testing-and-ci)
- [10. Documentation index](#10-documentation-index)
- [11. Troubleshooting](#11-troubleshooting)

---

## 1. What DocuSama is — and is not

**Is**

- A tenant-isolated RAG (retrieval-augmented generation) platform: every document,
  chunk, conversation, cache entry, and credit row is scoped to an organization
  and, where applicable, a workspace.
- A two-stage document pipeline with a hard safety gate: **no file is parsed before
  it passes per-format validation and a ClamAV antivirus scan.**
- A grounded-answer system: answers are rendered from validated evidence blocks.
  The model cannot cite a chunk it was never shown or a tool it never executed.
- A metered platform: every model call (chat and ingestion embedding) is priced in
  real dollars, reserved against a member's monthly budget before the call, and
  written to an append-only ledger at the actual cost.

**Is not**

- Not a generic chatbot: substantive answers require document evidence; an explicit
  "not found" is the correct output when evidence is absent.
- Not a monolith: the API, the ingestion worker, the web UI, and the evaluation
  harness are separate processes with separate dependencies and configuration.
- Not container-orchestrated from this repo: there is no Docker Compose or
  Dockerfile in the repository. You provision PostgreSQL/pgvector, object storage,
  and ClamAV yourself, then run each component with its native toolchain
  (Section 8).

---

## 2. System map

```mermaid
%%{init: {"theme":"base","themeVariables":{"primaryColor":"#f8fafc","primaryTextColor":"#0f172a","primaryBorderColor":"#94a3b8","lineColor":"#64748b","secondaryColor":"#e2e8f0","tertiaryColor":"#ffffff","clusterBkg":"#f8fafc","clusterBorder":"#cbd5e1","fontSize":"13px"}}}%%
flowchart LR
    subgraph clients["Clients"]
        UI["Frontend<br/>Next.js 16"]
        EVAL["Evaluation harness<br/>(acts as a real client)"]
    end
    subgraph api["Backend — FastAPI API"]
        API["REST + SSE<br/>api/ → services/"]
        RAG["RAG orchestrator<br/>agentic / pipeline modes"]
        GW["PolicyGateway<br/>model selection · retries · credits"]
        MCPGW["MCP gateway<br/>user-connected tools"]
    end
    subgraph worker["Document service — worker"]
        SEC["Stage 1 · Security<br/>validators + ClamAV"]
        ING["Stage 2 · Ingestion<br/>Docling → chunk → embed"]
    end
    subgraph infra["Shared infrastructure"]
        PG[("PostgreSQL + pgvector<br/>tenancy · documents · chunks<br/>audit trail · credit ledger")]
        OBJ[("S3-compatible storage<br/>R2 / MinIO / any S3")]
        SIS["User MCP servers<br/>HTTP/SSE only"]
        LLM["LLM providers<br/>OpenAI-compatible"]
        AV["ClamAV daemon<br/>port 3310 by default"]
    end
    UI -- "HTTPS + SSE" --> API
    EVAL -- "HTTP, like a real client" --> API
    EVAL -. "read-only audit evidence" .-> PG
    API --> RAG --> GW
    GW -- "retried, fallback-chained" --> LLM
    API --> PG
    API -- "presigned PUT/GET" --> OBJ
    API -- "SSRF-guarded" --> MCPGW --> SIS
    SEC -- "lease claims (SQL)" --> PG
    SEC -- "download staged object" --> OBJ
    SEC --> AV
    ING -- "chunks + embeddings<br/>+ ingestion credit rows" --> PG
    ING -- "embedding API" --> LLM
```

| Component | Role | Entry point | Guide |
|---|---|---|---|
| `backend/` | FastAPI API — tenancy, documents, chat/RAG, MCP, AI credits, platform model config | `uv run uvicorn main:app --reload` | [backend/README.md](backend/README.md) |
| `document_service/` | Background worker — security scan → extraction → chunking → embeddings → pgvector | `python main.py` | [document_service/README.md](document_service/README.md) |
| `frontend/` | Next.js 16 (App Router) web application | `npm run dev` | [frontend/README.md](frontend/README.md) |
| `evaluation/` | Standalone E2E evaluation harness (live / mock / shadow) | `python -m runner.main run rag_qa_core --mode live` | [evaluation/README.md](evaluation/README.md) |

Infrastructure notes:

- **PostgreSQL + pgvector is the shared contract.** Content tables include
  `organizations`, `workspaces`, `users`, `documents`, `document_versions`,
  `document_chunks`, `chat_conversations`, `chat_messages`, `semantic_cache`,
  `ai_credit_usage`, `ai_model_catalog`, and `document_review_actions`.
- **Object storage is shared too.** The backend issues presigned URLs; the worker
  downloads staged objects, and moves them between `unprocessed/`, `quarantined/`,
  and `safe/` prefixes as status changes.
- **The audit trail (`chat_messages`) is the RAG contract.** User queries, answers,
  retrieval records, and tool calls/results all persist there — it is what the
  evaluation harness scores in shadow mode.

---

## 3. Repository map

```text
DocIQ/
├── backend/                 FastAPI API (Python ≥3.14, uv)
│   ├── api/                 Thin HTTP routers — one controller per resource
│   ├── services/            Business logic + ownership/scope guards
│   │   └── ai/              gateway/ (selection, resilience, credits)
│   │                        gateways/ (provider adapters) · rag/ (orchestrator)
│   │                        guardrails/ · credits/
│   ├── database/models/     SQLAlchemy models (incl. pgvector chunks)
│   ├── core/                Auth, JWT, security primitives, error mapping
│   ├── middlewares/         slowapi rate limiting, SSE concurrency caps
│   ├── events/              Transactional outbox publisher (document-ready)
│   ├── dto/                 Pydantic request/response contracts
│   ├── tests/               unittest suites + characterization/ (pytest)
│   └── docs/                e.g. vector-index-migration.md (dimension runbook)
├── document_service/        Independent ingestion worker (own venv)
│   ├── main.py              Two-stage worker loop + optional health server
│   ├── security/            Per-format validators + ClamAV scanner
│   ├── intelligence/        Docling extraction, profiling, page classifier, routing
│   ├── chunking/            Structural + tabular chunkers
│   ├── embeddings/          Remote and local embedding providers
│   ├── vector_store/        Tenant-scoped pgvector repository
│   └── PIPELINE_FLOW.md     Decision-point-by-decision-point flow reference
├── frontend/                Next.js 16 App Router application
│   ├── app/                 Routes (chat, workspaces, settings, admin, …)
│   ├── components/          ui/ primitives · chat/ · documents/ · stats/
│   └── lib/                 API client, auth refresh, SSE parser, uploads
├── evaluation/              Standalone E2E harness (own venv, never imports app code)
│   ├── runner/              CLI + suite registry + engine + reports/gates
│   ├── scorers/             Deterministic scorers + Ragas / G-Eval adapters
│   ├── generators/          Synthetic goldens + dataset builders
│   ├── goldens/ · datasets/ Golden documents · 13 suite JSONL files (38 cases)
│   └── reports/             Per-run results.json / summary.json / report.html
├── Dummy Company - Asterline_DocuSama_Knowledge_Corpus/
│                            Synthetic 56-document evaluation corpus (fictional)
├── create_super_admin.py    Standalone first-super-admin bootstrap script
└── clamav/ · minio-data/    Local ClamAV staging / MinIO data (git-ignored)
```

---

## 4. End-to-end flow: upload to answer

Every document version moves through an explicit state machine
(`DocumentVersionStatus` in `backend/database/models/document_version.py`, mirrored
in `document_service/models/document.py`). The worker claims work with
time-boxed **leases** (`security_lease_expires_at`, `ingestion_lease_expires_at`)
under `FOR UPDATE SKIP LOCKED`, so multiple worker processes can run safely and a
crashed worker's jobs return to the pool when its lease expires.

```mermaid
%%{init: {"theme":"base","themeVariables":{"primaryColor":"#f8fafc","primaryTextColor":"#0f172a","primaryBorderColor":"#94a3b8","lineColor":"#64748b","fontSize":"13px"}}}%%
stateDiagram-v2
    direction TB
    [*] --> pending: backend receives multipart upload
    pending --> uploaded: upload completed (register/complete)
    uploaded --> security_running: Stage 1 claims security lease
    security_pending --> security_running: crash-recovery leftover, reclaimed
    security_running --> ingesting: validators + ClamAV pass
    security_running --> security_failed: quarantine verdict / validator or scan failure
    security_failed --> uploaded: retry (bounded, then dead-lettered)
    ingesting --> available: chunks + embeddings indexed
    ingesting --> processing_failed: extraction / embedding error
    processing_failed --> ingesting: lease retry with backoff
    available --> [*]: retrievable by RAG
    quarantined --> [*]: blocked from retrieval (admin action)
    aborted --> [*]: upload abandoned
```

**Invariants**

- A version is visible to retrieval **only** when `available`, and retrieval always
  resolves the **latest available version per document** within the caller's
  organization/workspace scope.
- Security precedes extraction — the ingestion stage never sees an unscanned file.
- A version becomes `available` **only** if ingestion produced searchable chunks
  (`chunks_indexed > 0`). Zero-chunk results are `processing_failed`, never a
  silent success, and never overwrite an existing searchable representation.
- The embedding spend is ledgered **only after successful ingestion**, attributed
  to the uploader, so retries and lost-lease attempts are never double-charged.

```mermaid
%%{init: {"theme":"base","themeVariables":{"primaryColor":"#f8fafc","primaryTextColor":"#0f172a","primaryBorderColor":"#94a3b8","lineColor":"#64748b","clusterBkg":"#f8fafc","clusterBorder":"#cbd5e1","fontSize":"13px"}}}%%
sequenceDiagram
    autonumber
    participant U as User
    participant F as Frontend
    participant B as Backend
    participant W as Worker
    participant DB as PostgreSQL + pgvector
    participant O as Object storage
    U->>F: select file, destination workspace/global
    F->>B: POST /document/register/init (presigned PUT)
    B-->>F: upload URL + version id (pending)
    F->>O: PUT file bytes direct to storage
    F->>B: POST /document/register/{version}/complete
    B->>DB: version uploaded (claimable)
    W->>DB: claim security lease, download object
    W->>W: per-format validators + ClamAV scan
    alt clean
        W->>DB: ingesting → extract, chunk, embed, index
        W->>DB: available (+ ingestion credit row)
    else threat / invalid
        W->>DB: security_failed / quarantined (blocked)
    end
    U->>F: ask a question in chat
    F->>B: POST /chat/conversations/{id}/messages/stream (SSE)
    B->>DB: tenant-scoped retrieval over available chunks
    B-->>F: streamed answer with validated citations
```

---

## 5. How an answer is produced

Per user message, `RagOrchestrator.answer_query`
(`backend/services/ai/rag/orchestrator.py`) runs a fixed sequence. The design rule
is: **routing judgment lives in the model; safety lives in code.** Deterministic
screens may refuse (input) or mask/flag (output) — they never decide routing.

```mermaid
%%{init: {"theme":"base","themeVariables":{"primaryColor":"#f8fafc","primaryTextColor":"#0f172a","primaryBorderColor":"#94a3b8","lineColor":"#64748b","secondaryColor":"#e2e8f0","clusterBkg":"#f8fafc","clusterBorder":"#cbd5e1","fontSize":"13px"}}}%%
flowchart TB
    classDef decision fill:#eff6ff,stroke:#2563eb,stroke-width:1.5px,color:#1e3a8a;
    classDef failure fill:#fef2f2,stroke:#dc2626,stroke-width:1.5px,color:#7f1d1d;
    classDef store fill:#faf5ff,stroke:#7c3aed,stroke-width:1.5px,color:#4c1d95;
    classDef done fill:#f0fdf4,stroke:#16a34a,stroke-width:1.5px,color:#14532d;
    MSG["user message"] --> P1["persist user message<br/>(crash-safe audit first)"]
    P1 --> IG{"input guardrail<br/>prompt-injection screen"}
    IG -- injection --> REF["canned refusal + audit metadata"]
    IG -- clean --> HIST["history: recent verbatim turns<br/>+ cached older-turn summary"]
    HIST --> CACHE{"semantic cache<br/>per-user, context-keyed,<br/>watermark-staled"}
    CACHE -- hit --> REPLAY["replay grounded answer<br/>+ stored citations"]
    CACHE -- miss --> MODE{"RAG_MODE"}
    MODE -- agentic (default) --> AG["agent loop is the router<br/>evidence tools · reply_conversationally<br/>ask_user · submit_answer"]
    MODE -- pipeline --> RT["typed router call<br/>strict TurnDecision, fails open"]
    RT --> RETR["embed → tenant-scoped retrieve → generate"]
    AG --> GATE{"typed submit gate<br/>evidence references required"}
    GATE -- ungrounded --> AG
    GATE -- grounded --> OUTG["output guardrail<br/>PII mask/flag + leak detection"]
    RETR --> OUTG
    OUTG --> VAL{"AnswerDraft blocks grounded?<br/>(checked in code)"}
    VAL -- no --> DROP["drop ungrounded blocks;<br/>empty draft → not_found reply"]
    VAL -- yes --> PERSIST
    DROP --> PERSIST["persist RETRIEVAL / TOOL_CALL / TOOL_RESULT<br/>+ ANSWER + credit ledger rows"]
    REPLAY --> PERSIST
    REF --> PERSIST
    PERSIST --> SSE["SSE stream to client"]
    class IG,CACHE,MODE,GATE,VAL decision;
    class REF failure;
    class PERSIST store;
    class SSE done;
```

Key consequences, enforced in code rather than prompted:

| Guarantee | Mechanism |
|---|---|
| No cross-tenant leakage | Retrieval SQL filters by `organization_id` (+ workspace scope) and latest `available` version; model-supplied document IDs can only narrow within the org |
| No invented citations | `AnswerDraft` blocks cite chunk IDs / executed tool-call IDs; refs are validated against what was actually shown/executed, ungrounded blocks never render |
| No stale or foreign cache hits | Semantic cache is **per-user**, keyed by the full answer context (query, scope, history, tool surface, prompt/guardrail/model versions), and staled by a document watermark |
| No silent failures | Only `GatewayError` is caught; every turn persists user message + answer/failed-answer audit rows |

Every underlying model call goes through one seam — `PolicyGateway`
(`backend/services/ai/gateway/policy.py`) — which selects task chains from the
database catalog (`generation`, `routing`, `light`), retries transient failures
with jittered backoff, advances through fallback candidates, and reserves/settles
AI credits per attempt. Details: [backend/README.md](backend/README.md).

---

## 6. Tenancy, roles, and security model

```mermaid
%%{init: {"theme":"base","themeVariables":{"primaryColor":"#f8fafc","primaryTextColor":"#0f172a","primaryBorderColor":"#94a3b8","lineColor":"#64748b","clusterBkg":"#f8fafc","clusterBorder":"#cbd5e1","fontSize":"13px"}}}%%
flowchart TB
    classDef store fill:#faf5ff,stroke:#7c3aed,stroke-width:1.5px,color:#4c1d95;
    ORG["Organization"] --> WS["Workspaces"]
    ORG --> GLB["Global documents<br/>(org-wide, workspaceId NULL)"]
    WS --> DOC["Workspace documents"]
    ORG --> USERS["Users with a role"]
    USERS -- "workspace membership" --> WS
    CONV["Conversations<br/>per-user, owner-checked"] --> SCOPE{"retrieval scope =<br/>conversation org + workspace"}
    SCOPE --> GLB
    SCOPE --> DOC
    class GLB,DOC store;
```

| Role (`UserRole`) | Scope of authority |
|---|---|
| `participant` | Member content: workspaces they belong to, own conversations, own MCP config, own credit balance |
| `org_admin` | Organization administration below super-admin level |
| `org_super_admin` | Full org administration, including member AI-credit budgets (`My Organization → AI credits`) |
| `super_admin` | **Platform** administration: gateways, model catalog, per-org task chains (`/admin/ai-gateways`) — the only role that can call those APIs |

Layers of protection, in request order: JWT auth → account state (temporary
passwords confined to the change-password flow; token-version revocation) →
slowapi rate limits (per-user on `/chat/*`, per-IP on auth endpoints) → per-user
SSE concurrency caps → ownership/scope guards in `services/` → tenant-scoped SQL
in retrieval. Full detail in [backend/README.md](backend/README.md).

---

## 7. Configuration at a glance

Each service loads **its own** `.env` from its own `.env.example` (the frontend has
no `.env.example` — it needs only `NEXT_PUBLIC_API_URL`, default
`http://localhost:8000`). AI gateways, model catalogs, prices, and per-org task
chains live in the **database**, managed by platform super-admins — they are not
environment variables.

| Area | Backend | Worker | Evaluation |
|---|---|---|---|
| Database | `POSTGRES_*` | `DATABASE_URL` | `EVAL_DB_*` (read-only role recommended) |
| Object storage | `R2_*` / `R2_ENDPOINT_URL` | `R2_*` / `R2_ENDPOINT` | — |
| Model selection | DB catalog + org task chains | — | `AI_GATEWAY_PROVIDER=mock` only for the mock adapter |
| Embeddings | Query model fixed in `services/ai/config.py`; `RAG_EMBEDDING_DIMENSIONS` | `EMBEDDING_PROVIDER`, `EMBEDDING_MODEL`, `VECTOR_DIMENSION` | — |
| RAG behavior | `RAG_MODE=agentic\|pipeline`, cache, guardrails, reranking (`RAG_RERANK_ENABLED`, default off) | `MIN_CHUNK_CHARS` (keep in sync with backend `RAG_MIN_CHUNK_CHARS`) | `RAG_CACHE_BYPASS=true` expected on the backend |
| MCP | `RAG_MCP_TOOL_POLICY`, `RAG_MCP_READ_ONLY_TOOLS`, `MCP_ALLOW_LOOPBACK` (dev/eval only) | — | `EVAL_ENABLE_MCP_CASES` |
| Credits | DB model prices (1 credit = 1 US cent budget unit; ledger in micro-dollars) | Reads the same DB catalog via raw SQL; no env pricing table | `EVAL_MAX_COST_USD` hard stop |
| Rate limits | `RATE_LIMIT_*` (`RATE_LIMIT_STORAGE_URI=redis://…` for multi-instance) | — | — |

> **Non-negotiable invariant:** the query embedding model + dimension must match
> ingestion exactly. The backend refuses to start when `RAG_EMBEDDING_DIMENSIONS`
> and `VECTOR_DIMENSION` disagree; a different model at the same dimension fails
> later, at query time. The default dimension is **4096** (Qwen3-Embedding-8B),
> which exceeds pgvector's ANN index limits (HNSW/IVFFlat ≤ 2000 dims) — vector
> search therefore uses tenant-scoped sequential scans. See
> `backend/docs/vector-index-migration.md` before changing dimensions/models.

---

## 8. Quickstart

**Prerequisites:** PostgreSQL with the `pgvector` extension reachable over TCP; an
S3-compatible bucket (or local MinIO); a ClamAV daemon for the worker's security
stage (default `127.0.0.1:3310`, sharing the `SECURITY_SCAN_DIR` staging
directory); Python 3.14 + [`uv`](https://docs.astral.sh/uv/) for the backend,
Python ≥ 3.11 for the worker, Node.js for the frontend, Python ≥ 3.12 for the
evaluation harness.

```bash
# 0. First platform super-admin (standalone; reads repo-root or backend/.env)
python create_super_admin.py

# 1. Backend API  →  http://localhost:8000  (interactive docs at /docs)
cd backend
cp .env.example .env        # fill in POSTGRES_*, R2_*, JWT_SECRET_KEY
uv run uvicorn main:app --reload

# 2. Document worker (separate venv, separate process — run from repo root layout)
cd document_service
cp .env.example .env        # DATABASE_URL, R2_*, EMBEDDING_*, CLAMAV_*
pip install -r requirements.txt
pip install -e .            # makes the document_service package importable (main.py uses absolute imports)
python main.py

# 3. Frontend  →  http://localhost:3000
cd frontend
npm install
npm run dev                 # set NEXT_PUBLIC_API_URL if the API is not on :8000

# 4. Prove it end-to-end at zero cost (needs backend running)
cd evaluation
uv sync
cp .env.example .env
python -m runner.main run small_talk --mode mock --strict
```

Notes:

- In the Platform Admin UI (`/admin/ai-gateways`, super-admin only) register at
  least one gateway + model and mark a default before live chat can work; chat
  calls fail explicitly when no eligible model is configured — there is no
  environment chat-model fallback.
- The worker alone does nothing useful without the backend writing `uploaded`
  versions, and documents stay unanswerable until the worker finishes ingestion.
- Health checks: backend `GET /health` (plus `/docs`); worker optional
  `HEALTH_PORT` serves `/healthz`, `/readyz`, `/metrics`.

---

## 9. Testing and CI

CI (`.github/workflows/tests.yml`) runs four jobs on every push/PR to `main`:

| Job | Command (from the service directory) | Needs |
|---|---|---|
| Backend unit | `uv run python -m unittest discover -s tests -v` | Nothing (DB-free fakes) |
| Backend characterization | `uv run pytest -q tests/characterization` | Nothing — see [backend/tests/characterization/README.md](backend/tests/characterization/README.md) |
| Backend integration | `RUN_DB_TESTS=1` + 4 named modules (workspace isolation, gateway credits, semantic cache, RAG Postgres) | Postgres + pgvector service |
| Backend import check | `uv run python -c "from main import app"` | Nothing |
| Document service | `python -m unittest discover -s document_service/tests -t . -v` **from repo root** | Nothing (DB-free) |
| Evaluation offline | `uv run python -m unittest discover -s tests -v` | Nothing |
| Evaluation mock E2E | Boots the real backend (mock gateway) + Postgres, runs a doc-free suite over HTTP | Postgres + pgvector service |

Scale at time of writing (verified against the tree): backend **49 test files**
(unit/integration + characterization; ~745 `test_` functions), worker **3 unit
test files (45 tests)** plus a manual live `e2e_flow_test.py`, evaluation
**1 offline test file (33 tests)**. The frontend has **no test script** —
`npm run build && npm run lint` is its gate.

---

## 10. Documentation index

| Document | What it covers |
|---|---|
| [backend/README.md](backend/README.md) | API routes, layering, RAG pipeline deep dive, gateway/credits/MCP, backend configuration and tests |
| [document_service/README.md](document_service/README.md) | Worker stages, configuration, extraction engines, health server, completion/privacy policy |
| [document_service/PIPELINE_FLOW.md](document_service/PIPELINE_FLOW.md) | Every decision point in the worker, with a full Mermaid flow map |
| [frontend/README.md](frontend/README.md) | Routes, component/lib map, API-client resilience contract, security headers |
| [evaluation/README.md](evaluation/README.md) | Run modes, all 13 suites, scorers, gates/baselines, cost discipline |
| [backend/tests/characterization/README.md](backend/tests/characterization/README.md) | Characterization harness, frozen-behavior fixtures, known-defect regressions |
| [Dummy Company … Corpus/README.md](<Dummy Company - Asterline_DocuSama_Knowledge_Corpus/README.md>) | The fictional 56-document Asterline corpus: filing, formats, evaluation questions |
| `backend/docs/vector-index-migration.md` | Coordinated embedding-dimension / ANN migration runbook |
| `CLAUDE.md` | Contributor/agent guidance for working in this repo |

---

## 11. Troubleshooting

| Symptom | Most likely cause | Fix |
|---|---|---|
| Backend refuses to start, embedding dimension error | `RAG_EMBEDDING_DIMENSIONS` ≠ `VECTOR_DIMENSION` | Align both env vars (default 4096) and the `document_chunks.embedding` column; see the migration runbook |
| Chat answers "not found" for a just-uploaded file | Version not yet `available`, or wrong chat destination (global vs workspace) | Check `document_versions.status` in DB; ask in the workspace the document belongs to (global docs are visible everywhere) |
| Documents stuck in `ingesting` forever | Worker in security-only mode (embedding provider failed at boot) or no worker running | Check worker logs; verify `EMBEDDING_PROVIDER`/`VECTOR_DIMENSION`; `/readyz` reports pipeline readiness |
| Live chat fails with gateway errors, mock works | No eligible model configured in DB | Platform Admin → AI Gateways: add gateway + model, set default / org task chain |
| `402` in chat | Member's monthly AI-credit budget exhausted or below the per-attempt estimate | Org super-admin raises the allocation (My Organization → AI credits) |
| `429` in chat/auth | slowapi window exceeded (chat: per user; auth: per IP) | Wait for `Retry-After`; for multi-instance use `RATE_LIMIT_STORAGE_URI=redis://…` |
| Evaluation scores look "too good" / identical repeats | Semantic cache served benchmark repeats | Run the backend with `RAG_CACHE_BYPASS=true`; the harness records the flag in `run_meta` |

---

*All diagrams in this guide are Mermaid source embedded in Markdown — they render on
GitHub and stay diffable alongside the code. When behavior changes, update the
diagram and the prose in the same commit.*
