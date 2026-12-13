# DocuSama Backend — API & AI Service Guide

The backend is the **FastAPI service** at the center of DocuSama: multi-tenant
identity and workspaces, document registration and lifecycle, SSE chat over a
tenant-scoped vector index, per-user MCP tool integrations, metered AI credits,
and platform-admin AI gateway/model configuration. This guide is self-sufficient
for backend work; for the whole-system view start at the [root README](../README.md).

| Fact | Value |
|---|---|
| Runtime | Python ≥ 3.14 (`pyproject.toml`, `.python-version`: `3.14`), managed with [uv](https://docs.astral.sh/uv/) |
| Framework | FastAPI ≥ 0.165 (`fastapi[standard]`), SQLAlchemy 2.0, psycopg 3, pgvector |
| Entry point | `main.py` → `app` (`uv run uvicorn main:app --reload`); interactive OpenAPI at `/docs` |
| Health | `GET /` (service banner), `GET /health` (503 when any check fails) |
| Database | PostgreSQL + pgvector (`init_db()` creates the vector extension and tables at startup) |
| Config | `backend/.env` from `.env.example`; AI gateway/model/pricing data lives in the **database**, not env |

## Contents

- [1. Quickstart](#1-quickstart)
- [2. Layering and request flow](#2-layering-and-request-flow)
- [3. API surface](#3-api-surface)
- [4. Tenancy, auth, and authorization](#4-tenancy-auth-and-authorization)
- [5. Document lifecycle (API side)](#5-document-lifecycle-api-side)
- [6. RAG pipeline](#6-rag-pipeline)
- [7. Model gateway: selection, resilience, credits](#7-model-gateway-selection-resilience-credits)
- [8. MCP integrations](#8-mcp-integrations)
- [9. Request protections](#9-request-protections)
- [10. Configuration reference](#10-configuration-reference)
- [11. Testing](#11-testing)
- [12. Troubleshooting](#12-troubleshooting)

---

## 1. Quickstart

```bash
cd backend
cp .env.example .env     # POSTGRES_*, R2_*, JWT_SECRET_KEY are the essentials
uv sync                  # installs runtime + dev (pytest) dependencies
uv run uvicorn main:app --reload   # http://localhost:8000, docs at /docs
```

Startup (`lifespan` in `main.py`): initializes the database, verifies the event
publisher configuration (a named-but-unconfigured production transport fails
startup instead of silently swallowing `document-ready` events), best-effort
ensures the object bucket exists (storage problems defer to first use so the API
can still serve), and shuts the chat-turn worker pool down cleanly on exit.

First platform super-admin (no account exists in a fresh database):

```bash
python ../create_super_admin.py   # standalone script; reads backend/.env or env vars
```

Before live chat works, a platform super-admin must register at least one gateway
+ model in **Platform Admin → AI Gateways** (`/admin/ai-gateways`) and mark a
default. With no eligible configured model, chat calls fail explicitly — there is
deliberately **no environment- or code-defined chat-model fallback** (the scripted
`mock` gateway exists only for evaluation, via `AI_GATEWAY_PROVIDER=mock`).

---

## 2. Layering and request flow

```mermaid
%%{init: {"theme":"base","themeVariables":{"primaryColor":"#f8fafc","primaryTextColor":"#0f172a","primaryBorderColor":"#94a3b8","lineColor":"#64748b","secondaryColor":"#e2e8f0","tertiaryColor":"#ffffff","clusterBkg":"#f8fafc","clusterBorder":"#cbd5e1","fontSize":"13px"}}}%%
flowchart TB
    subgraph interface["Interface layer"]
        API["api/ — thin HTTP routers<br/>one controller per resource"]
        DTO["dto/ — Pydantic request/response contracts"]
    end
    subgraph business["Business layer"]
        SVC["services/ — handlers with<br/>ownership & scope guards"]
        AI["services/ai/ — RAG + gateway<br/>rag/ · gateway/ · gateways/<br/>guardrails/ · credits/"]
    end
    subgraph cross["Cross-cutting"]
        CORE["core/ — JWT, auth dependencies,<br/>security, Fernet secret box, error mapping"]
        MW["middlewares/ — slowapi rate limiting,<br/>SSE concurrency caps"]
        TEL["utils/telemetry.py — correlation IDs<br/>+ HTTP RED metrics (outermost)"]
        EVT["events/ — transactional outbox<br/>document-ready publisher"]
    end
    subgraph data["Persistence"]
        DB[("database/ — SQLAlchemy models<br/>pgvector · semantic cache · credit ledger")]
        OBJ[("Object storage<br/>presigned PUT/GET (boto3)")]
    end
    MW -.->|"wraps every request"| API
    TEL -.->|"wraps everything, incl. SSE"| API
    API --> SVC
    SVC --> AI
    SVC --> DB
    AI --> DB
    API --> DTO
    SVC --> DTO
    CORE -.->|"used by"| API
    CORE -.-> SVC
    SVC -.-> EVT
    SVC --> OBJ
```

Conventions that hold across the codebase:

- **Routers stay thin.** Controllers parse/authorize at the edge; all ownership
  and scope checks live in `services/` handlers. App errors (`AppError` hierarchy
  in `core/exception_handler.py`) map to HTTP status + structured
  `{error, detail}` bodies; unexpected exceptions map to a safe generic 500.
- **Conversations are per-user and owner-checked.** Retrieval scope is always
  derived from the conversation's organization + workspace — never from model
  output. Model-supplied `document_ids` can only narrow within the org.
- **Chat turns run on a bounded worker pool** (`middlewares/stream_concurrency.py`,
  `CHAT_TURN_WORKERS`) with one absolute turn deadline (`RAG_TURN_DEADLINE_SECONDS`,
  default 150s) propagated to every blocking operation in the turn.

Key modules:

| Module | Responsibility |
|---|---|
| `services/ai/rag/orchestrator.py` | Per-turn sequence: audit-first persist → guardrails → history → cache → routing → answer → audit + SSE |
| `services/ai/rag/agent.py` | Agentic loop: native tool calls, typed `AnswerDraft` submit gate, quotas |
| `services/ai/rag/router.py` | Pipeline mode: one typed router call returning strict `TurnDecision` |
| `services/ai/rag/retrieval.py` | Tenant-scoped pgvector retrieval (latest `available` version per document) |
| `services/ai/rag/sql_tool.py` | `query_data` — sqlglot-AST-validated SQL over scoped views |
| `services/ai/rag/semantic_cache.py` | Per-user, context-keyed response cache with document watermark |
| `services/ai/gateway/policy.py` | `PolicyGateway`: task-chain selection, credit reserve/settle, ledgering |
| `services/ai/gateway/resilience.py` | Failure classification, jittered retries, circuit breakers, bulkheads |
| `services/ai/gateways/` | `BaseGateway` ABC + OpenAI-compatible adapter + scripted mock |
| `services/ai/guardrails/` | Deterministic input-injection screen; output PII mask/flag + leak detection |
| `services/ai/credits/` | Pricing (`provider:model`, DB catalog first) + allocation/reservation service |

---

## 3. API surface

Ten routers are mounted in `main.py`. Interactive schema: `GET /docs`.

| Router (file) | Prefix | Purpose |
|---|---|---|
| `base_controller.py` | — | `GET /`, `GET /health` |
| `user_controller.py` | `/user` | Login, refresh, logout, change-password; user CRUD + role patch + credential reset under `/organization/{id}/users` |
| `organization_controller.py` | `/organization` | Create/list/patch organizations; org-admin credential reset |
| `workspace_controller.py` | `/workspace` | Workspace CRUD + member management |
| `document_controller.py` | `/document` | Register/initiate/complete uploads, list/global list, version download/delete, quarantine/mark-safe, review actions |
| `chat_controller.py` | `/chat` | Conversations CRUD, message history, non-stream + SSE stream message endpoints |
| `consumption_controller.py` | `/consumption` | Personal and organization consumption stats (`/me`, timeseries) |
| `ai_credits_controller.py` | — | Member budgets (`PUT/GET /organization/{id}/ai-credits…`), `/ai-credits/me`, history, timeseries |
| `ai_model_config_controller.py` | `/admin/ai-gateways` | **Platform super-admin only:** gateways, model catalog (+ prices), allowed models, per-org task chains |
| `mcp_controller.py` | `/user/mcp` | Per-user MCP config (`GET/PUT /config`) + tool-calling toggle (`PUT /tool-calling`) |

Notable endpoints:

```text
POST /document/register/init                       → presigned PUT + version (pending)
POST /document/register/{version_id}/complete      → version uploaded (worker-claimable)
GET  /document/{document_id}/versions/{id}/download
POST /chat/conversations/{id}/messages/stream      → SSE turn (idempotent via client key)
GET  /ai-credits/me | /ai-credits/me/timeseries
PUT  /organization/{id}/ai-credits/{user_id}       → set member monthly budget (cents)
GET  /admin/ai-gateways                            → gateway registry (super-admin)
```

---

## 4. Tenancy, auth, and authorization

**Tenancy shape:** Organization → Workspaces + Global documents
(`scope=global`, `workspaceId NULL`, visible to every member) + Users. Workspace
documents (`scope=workspace`) are visible only to that workspace's members.
Conversations belong to one user inside one org and optionally one workspace;
their scope defines what retrieval may see.

**Roles** (`database/models/user.py` — `UserRole`):

| Role | Authority |
|---|---|
| `participant` | Own content: member workspaces, own conversations, own MCP config, own credit balance |
| `org_admin` | Organization administration |
| `org_super_admin` | Full org administration incl. member AI-credit budgets |
| `super_admin` | **Platform only:** `/admin/ai-gateways` APIs (gateways, catalog, task chains). Org admins have no access there |

**Auth mechanics** (`core/jwt_handler.py`, `core/auth_dependencies.py`,
`services/refresh_sessions.py`):

- JWT access tokens (statements of `tv` — a per-user `token_version` counter that
  increments on password reset/change, role change, and refresh-token reuse
  detection; mismatches are rejected), rotating refresh sessions,
  `JWT_ISSUER`/`JWT_AUDIENCE`/`JWT_KEY_ID` claims (`JWT_ALLOW_LEGACY_TOKENS` for
  migration), Argon2 password hashing.
- Generated temporary passwords set `password_must_change`: the account is
  confined to change-password + logout until replaced (`PASSWORD_MIN_LENGTH`
  enforced). The frontend mirrors this confinement.
- Gateway API keys and per-user MCP header secrets are Fernet-encrypted at rest
  (`core/secret_box.py`, key derived from `JWT_SECRET_KEY`).

---

## 5. Document lifecycle (API side)

The API owns registration; the worker owns security + ingestion (detail in the
[worker guide](../document_service/README.md)). Statuses
(`DocumentVersionStatus`): `pending → uploaded → security_running → ingesting →
available`, with `security_failed` / `processing_failed` retry loops,
`quarantined` (blocked by verdict or admin) and `aborted` terminals, and
`security_pending` as a crash-recovery leftover state. Only `available` versions
are retrievable, always resolving the latest available version per document.

Upload flow: `POST /document/register/init` creates the pending version and
returns a presigned PUT; the client uploads bytes directly to object storage;
`POST /document/register/{version_id}/complete` flips it to `uploaded`, after
which the worker's leases take over. Admin endpoints `…/quarantine` and
`…/mark-safe` exist for operator intervention on individual versions.

---

## 6. RAG pipeline

Per message, `RagOrchestrator.answer_query` runs this fixed sequence. **Routing
judgment lives in the model; safety lives in code** — deterministic screens REFUSE
(input) or MASK/FLAG (output), never route.

```mermaid
%%{init: {"theme":"base","themeVariables":{"primaryColor":"#f8fafc","primaryTextColor":"#0f172a","primaryBorderColor":"#94a3b8","lineColor":"#64748b","secondaryColor":"#e2e8f0","clusterBkg":"#f8fafc","clusterBorder":"#cbd5e1","fontSize":"13px"}}}%%
flowchart TB
    classDef decision fill:#eff6ff,stroke:#2563eb,stroke-width:1.5px,color:#1e3a8a;
    classDef failure fill:#fef2f2,stroke:#dc2626,stroke-width:1.5px,color:#7f1d1d;
    classDef store fill:#faf5ff,stroke:#7c3aed,stroke-width:1.5px,color:#4c1d95;
    classDef done fill:#f0fdf4,stroke:#16a34a,stroke-width:1.5px,color:#14532d;
    MSG["user message"] --> P1["persist QUERY row<br/>(crash-safe audit first)"]
    P1 --> SOC{"pure-social preflight?<br/>(greeting/thanks — provider-free)"}
    SOC -- yes --> CHAT["reply_conversationally path"]
    SOC -- no --> IG{"input guardrail<br/>prompt-injection screen"}
    IG -- injection --> REF["canned refusal + violation audit metadata"]
    IG -- clean --> HIST["history: recent verbatim turns<br/>+ cached older summary<br/>(QUERY/ANSWER rows only)"]
    HIST --> CACHE{"semantic cache probe<br/>per-user · CacheKeyV2 context key<br/>exact → cosine · watermark-staled"}
    CACHE -- hit --> REPLAY["replay cached answer + citations<br/>(flagged cache_hit)"]
    CACHE -- miss --> MODE{"RAG_MODE + per-user<br/>tool_calling_enabled"}
    MODE -- agentic --> AG["agent loop IS the router<br/>search_documents · query_data · list_documents<br/>compare_document_versions · MCP tools<br/>reply_conversationally · ask_user · submit_answer"]
    MODE -- pipeline --> RT["one typed router call → TurnDecision<br/>(standalone Q + intent + source + subqueries;<br/>router failure fails open to document_qa)"]
    RT --> CI{"closed intent?<br/>capability · inventory · self-profile · small_talk"}
    CI -- yes --> CODE["code-rendered reply<br/>(presentation is a code contract)"]
    CI -- no --> SUB{"subqueries?"}
    SUB -- yes --> COMP["retrieve each part (≤ RAG_MAX_SUB_QUERIES)<br/>→ generate once → synthesize"]
    SUB -- no --> RETR["embed → tenant-scoped retrieve<br/>(top_k / max_per_doc / max_distance) → generate"]
    AG --> GATE{"typed submit gate<br/>chunk-id / executed tool_call_id refs"}
    GATE -- "no evidence ref" --> NUDGE["refused once with evidence nudge"]
    NUDGE --> AG
    GATE -- grounded --> OG
    COMP --> OG["output guardrail: PII mask/flag<br/>+ system-prompt leak detection"]
    RETR --> OG
    OG --> VAL{"AnswerDraft blocks grounded?"}
    VAL -- ungrounded block --> DROP["drop block; empty draft →<br/>canned not_found reply"]
    VAL -- ok --> STORE
    DROP --> STORE{"cacheable grounded answer?"}
    STORE -- yes --> STORED["store payload + sources,<br/>stamped with doc watermark"]
    STORE -- no --> P2
    STORED --> P2
    REPLAY --> P2
    CHAT --> P2
    CODE --> P2
    REF --> P2
    P2["persist RETRIEVAL + TOOL_CALL/TOOL_RESULT (agentic)<br/>+ ANSWER rows; credit ledger via gateway"]
    P2 --> SSE["SSE events to client"]
    class SOC,IG,CACHE,MODE,CI,SUB,GATE,VAL,STORE decision;
    class REF failure;
    class P2 store;
    class SSE done;
```

Invariants enforced in code:

| Invariant | Where |
|---|---|
| Tenant scoping in retrieval SQL (`organization_id` filter, latest `available` version/doc, min-chunk-chars floor) | `rag/retrieval.py` |
| Answer grounding — blocks cite `document_chunk_ids` / `evidence_call_ids`, validated against chunks shown and tools executed | `rag/agent.py`, `rag/answer.py`, `rag/grounding.py` |
| Deterministic screens never route | `guardrails/pipeline.py` (+ `provisional.py`) |
| Only `GatewayError` is caught; user message + failed-answer rows always persist | orchestrator error path |
| History reads only `QUERY`/`ANSWER` rows | `rag/history.py` |
| Cache can never cross user/context or outlive evidence | `rag/semantic_cache.py` — per-user `CacheKeyV2`, watermark staleness, document-only turns cached (MCP/SQL/hybrid refused) |
| SQL tool safety | `rag/sql_tool.py` — sqlglot AST validation over scoped views only |

Agent-loop quotas (defaults, all env-tunable): ≤ 6 evidence-tool iterations
(+1 submit iteration), ≤ 4 tool calls per model response, ≤ 16 per turn, ≤ 6 MCP
calls per server per turn, and the 150s whole-turn deadline. The per-user
`tool_calling_enabled` toggle (Settings UI; off = fast pipeline path) never
re-embeds MCP tools.

---

## 7. Model gateway: selection, resilience, credits

Every model call goes through `PolicyGateway` (`services/ai/gateway/policy.py`),
which wraps provider adapters (`services/ai/gateways/`) behind the same
`BaseGateway` interface. Gateway URLs/API keys, the model catalog, prices, and
per-org task chains are **database-managed by platform super-admins** — the generic
OpenAI-compatible adapter is built from the registry row at call time.

```mermaid
%%{init: {"theme":"base","themeVariables":{"primaryColor":"#f8fafc","primaryTextColor":"#0f172a","primaryBorderColor":"#94a3b8","lineColor":"#64748b","clusterBkg":"#f8fafc","clusterBorder":"#cbd5e1","fontSize":"13px"}}}%%
flowchart TB
    classDef decision fill:#eff6ff,stroke:#2563eb,stroke-width:1.5px,color:#1e3a8a;
    classDef failure fill:#fef2f2,stroke:#dc2626,stroke-width:1.5px,color:#7f1d1d;
    classDef store fill:#faf5ff,stroke:#7c3aed,stroke-width:1.5px,color:#4c1d95;
    classDef done fill:#f0fdf4,stroke:#16a34a,stroke-width:1.5px,color:#14532d;
    CALL["call with task = generation | routing | light<br/>(embeddings use the fixed query model)"] --> CHAIN["candidate chain from DB:<br/>per-org task chain (primary + 2 fallbacks)<br/>→ default gateway's eligible catalog"]
    CHAIN --> CTX{"AI request context set?<br/>(orchestrator sets org + user per turn)"}
    CTX -- no --> TRY
    CTX -- yes --> EST{"reserve attempt estimate<br/>(prompt estimate + output cap)<br/>under allocation-row lock"}
    EST -- exceeds budget --> E402["402 AiCreditsExhausted"]
    EST -- reserved --> TRY{"one provider attempt<br/>(bulkhead-gated)"}
    TRY -- transient 429/5xx/timeout --> BO["jittered exponential backoff<br/>Retry-After honored · ≤ RAG_GATEWAY_MAX_RETRIES"]
    BO --> EST
    TRY -- permanent 4xx/schema --> NEXT
    TRY -- "candidate exhausted / breaker open" --> NEXT{"more chain candidates<br/>within RAG_GATEWAY_TOTAL_TIMEOUT?"}
    NEXT -- yes --> EST
    NEXT -- no --> GERR["GatewayError listing every attempt"]
    TRY -- success --> LED["settle: release hold, write actual usage<br/>cost_micros locked at call-time prices"]
    LED --> OK["result to caller"]
    class CTX,EST,TRY,NEXT decision;
    class E402,GERR failure;
    class LED store;
    class OK done;
```

| Task | Serves | Selection |
|---|---|---|
| `generation` | Agentic loop, answer synthesis | Org task chain → default gateway catalog |
| `routing` | Pipeline router / query rewrite | Org task chain → default gateway catalog |
| `light` | Conversational replies, history summaries | Org task chain → default gateway catalog |
| query embedding | Retrieval + cache embeddings | **Fixed in code** (`services/ai/config.py`, default `Qwen/Qwen3-Embedding-8B`) — changing it changes the vector space |

**Resilience** (`gateway/resilience.py`): failures are classified
transient/permanent/cancelled; only transient failures retry on the same
candidate (full-jitter backoff, default 2 retries × 0.5s base, `Retry-After`
honored as a floor); permanent failures advance the chain immediately. Per-provider
circuit breakers (default: open after 5 consecutive transient failures, 30s
cooldown, half-open probe) and bulkheads (8/provider, 32 global) bound concurrency.
One shared deadline (`RAG_GATEWAY_TOTAL_TIMEOUT`, default 120s) covers all attempts
and fallbacks.

**Credits** (`credits/pricing.py`, `credits/service.py`): **1 credit = 1 US cent**
is the budget unit; the ledger (`ai_credit_usage`) stores exact **micro-dollars**
locked at call-time prices, keyed `provider:model` — DB catalog prices first
(TTL-cached 60s), then built-in defaults (e.g. Qwen3-30B-A3B-Instruct-2507
$0.10/$0.30 per 1M in/out; Qwen3-Embedding-8B $0.02 input), then conservative
fallbacks ($0.50/$1.50 per 1M) so unpriced models never bill zero. Monthly balance
= allocation − current-period (UTC `YYYY-MM`) usage − active reservations; reset
is automatic on the 1st (no cron). Reservations use the allocation row lock
(`ai_credit_reservations`); settlement replaces the hold with actual usage
atomically. Two spend categories everywhere: **ingestion** (worker, attributed to
the uploader) and **response** (backend, attributed to the conversation owner).
Every allocation change is audited in `ai_credit_allocation_history`.

Data-model note: with the default 4096-dim embeddings there is **no pgvector ANN
index** (HNSW/IVFFlat cap at 2000 dims, halfvec at 4000) — retrieval is a
tenant-scoped sequential scan, acceptable at current scale. See
[`docs/vector-index-migration.md`](docs/vector-index-migration.md) before any
dimension/model change.

---

## 8. MCP integrations

Users connect remote MCP servers per account (Settings → MCP, or
`PUT /user/mcp/config`): a Claude-style `{"mcpServers": {...}}` document with
**HTTP/SSE transports only** (`stdio` is rejected), validated against SSRF rules;
optional per-server `headers` are Fernet-encrypted at rest. `MCP_ALLOW_LOOPBACK=true`
permits plaintext `http://127.0.0.1:<port>/mcp` for local dev/evaluation only.

Tool exposure policy (`RAG_MCP_TOOL_POLICY`, default `read_only`, fail-closed):
a tool is exposed only when its exact `endpoint::tool_name` pair is listed in
`RAG_MCP_READ_ONLY_TOOLS` **and** the server annotates it `readOnlyHint=true`
(annotation alone is never permission; a small explicitly-listed unannotated set
is supported via `RAG_MCP_READ_ONLY_UNANNOTATED_TOOLS`). `all` is an explicit
operator opt-in exposing every tool including side-effecting ones. Catalogs are
TTL-cached (`RAG_MCP_CATALOG_TTL_SECONDS`, default 1800s) with semantic tool
ranking as a fallback when lexical matching finds nothing
(`RAG_MCP_SEMANTIC_TOOLS`, default on; `RAG_MCP_SEMANTIC_DISTANCE` default 0.72).
Timeouts: connect 6s / tool 30s / max 64 tools by default.

---

## 9. Request protections

```mermaid
%%{init: {"theme":"base","themeVariables":{"primaryColor":"#f8fafc","primaryTextColor":"#0f172a","primaryBorderColor":"#94a3b8","lineColor":"#64748b","fontSize":"13px"}}}%%
flowchart LR
    classDef decision fill:#eff6ff,stroke:#2563eb,stroke-width:1.5px,color:#1e3a8a;
    classDef failure fill:#fef2f2,stroke:#dc2626,stroke-width:1.5px,color:#7f1d1d;
    classDef done fill:#f0fdf4,stroke:#16a34a,stroke-width:1.5px,color:#14532d;
    REQ["request"] --> RL{"slowapi limits<br/>per-USER on /chat/* (JWT-resolved,<br/>else per-IP) · per-IP on auth"}
    RL -- over --> R429["429 + Retry-After"]
    RL -- ok --> CONC{"SSE stream?<br/>per-user concurrency semaphore"}
    CONC -- cap hit --> R429
    CONC -- ok --> ROUTE["api/ → services/ (scope guards)"]
    ROUTE --> CG["input guardrail → RAG → output guardrail"]
    CG --> RES["response / SSE"]
    class RL,CONC decision;
    class R429 failure;
    class RES done;
```

- **Rate limiting** (slowapi, `middlewares/rate_limiting.py`): defaults
  `RATE_LIMIT_CHAT_PER_MIN=30` (per user), `RATE_LIMIT_AUTH_PER_MIN=10` (per IP),
  disable with `RATE_LIMIT_ENABLED=false`. `RATE_LIMIT_STORAGE_URI=redis://…`
  makes limits multi-instance with zero code change. SSE slots are released in the
  generator's `finally` — never leaked on disconnect.
- **Guardrails** (`RAG_GUARDRAILS_*`, all default on): input injection screen
  REFUSES with a canned reply (violations audited); output PII action is
  `mask` (default) / `flag` / `off`, plus system-prompt leak detection.
- **CORS** from `CORS_ALLOWED_ORIGINS` (default `http://localhost:3000`), with
  credentials allowed.

---

## 10. Configuration reference

Authoritative list with comments: [`backend/.env.example`](.env.example). Key
groups below show code defaults where they exist (`services/ai/config.py` unless
noted) — `.env.example` values may override at deploy time.

| Group | Variables (default) | Notes |
|---|---|---|
| Database | `POSTGRES_HOST` (localhost), `POSTGRES_PORT` (5432), `POSTGRES_DB`, `POSTGRES_USERNAME`, `POSTGRES_PASSWORD`, `POSTGRES_SSLMODE` | `DB_POOL_*`, `DB_STATEMENT_TIMEOUT_MS`, lock timeouts |
| Storage | `R2_ACCOUNT_ID/ACCESS_KEY_ID/SECRET_ACCESS_KEY/BUCKET_NAME`, `R2_ENDPOINT_URL`, `R2_OBJECT_CHUNK_SIZE`, `R2_PRESIGN_EXPIRY_SECONDS` | Any S3-compatible store via endpoint URL |
| Auth | `JWT_SECRET_KEY` (required in practice), `JWT_ACCESS_TOKEN_EXPIRE_MINUTES`, `JWT_REFRESH_TOKEN_EXPIRE_DAYS`, `JWT_ISSUER/AUDIENCE/KEY_ID`, `JWT_ALLOW_LEGACY_TOKENS`, `PASSWORD_MIN_LENGTH`, `REFRESH_SESSION_REQUIRED` | |
| Gateway resilience | `AI_GATEWAY_PROVIDER` (database; `mock` = eval adapter), `RAG_GATEWAY_MAX_RETRIES` (2), `RAG_GATEWAY_RETRY_BASE_S` (0.5), `RAG_GATEWAY_TOTAL_TIMEOUT` (120), `RAG_GATEWAY_CIRCUIT_THRESHOLD` (5), `RAG_GATEWAY_CIRCUIT_COOLDOWN_S` (30), `RAG_GATEWAY_BULKHEAD_PER_PROVIDER` (8), `RAG_GATEWAY_BULKHEAD_GLOBAL` (32) | Model selection/prices are DB-managed |
| RAG mode | `RAG_MODE` (`agentic`), `RAG_AGENT_MAX_TOOL_ITERATIONS` (6), `…_PER_RESPONSE` (4), `…_PER_TURN` (16), `RAG_AGENT_MAX_MCP_CALLS_PER_SERVER` (6), `RAG_AGENT_LIST_DOCS_PAGE_SIZE` (25), `RAG_TURN_DEADLINE_SECONDS` (150), `CHAT_TURN_WORKERS`, `RAG_STREAM_MAX_BYTES` | |
| Retrieval | `RAG_TOP_K` (10), `RAG_MAX_PER_DOC` (4), `RAG_MAX_DISTANCE` (0.85), `RAG_MIN_CHUNK_CHARS` (80 — keep in sync with worker `MIN_CHUNK_CHARS`), `RAG_RERANK_ENABLED` (false), `RAG_RERANK_TOP_N` (20), `RAG_RERANK_WEIGHT` (0.25) | |
| Embeddings | Query model fixed in code; `RAG_EMBEDDING_DIMENSIONS` (4096), `VECTOR_DIMENSION` (4096 — must match, startup fails otherwise), `RAG_EMBEDDING_TIMEOUT` (60) | See Section 7 note on ANN limits |
| Tokens/history | `RAG_MAX_PROMPT_TOKENS` (24000), `RAG_HISTORY_SHARE` (0.20), `RAG_HISTORY_RECENT_TURNS` (6), `RAG_HISTORY_MAX_TURNS` (30), `RAG_MAX_OUTPUT_TOKENS` (2000), `RAG_TEMPERATURE` (0.1), `RAG_MAX_SUB_QUERIES` (3), `RAG_MAX_QUERY_CHARS` (2000), `RAG_INTENT_TIMEOUT` (8), router/rewrite token caps (1536/1024) | Validated at startup (`AIConfig.validate`) |
| Semantic cache | `RAG_SEMANTIC_CACHE_ENABLED` (true), `RAG_CACHE_BYPASS` (false — set true for honest eval), `RAG_SEMANTIC_CACHE_THRESHOLD` (0.08), `RAG_SEMANTIC_CACHE_MAX_ENTRIES` (500) | |
| Guardrails | `RAG_GUARDRAILS_ENABLED` (true), `RAG_GUARDRAILS_INPUT_INJECTION` (true), `RAG_GUARDRAILS_OUTPUT_PII` (true), `RAG_GUARDRAILS_OUTPUT_PII_ACTION` (`mask`) | |
| MCP | `RAG_MCP_TOOL_POLICY` (`read_only`), `RAG_MCP_READ_ONLY_TOOLS`, `RAG_MCP_READ_ONLY_UNANNOTATED_TOOLS`, `RAG_MCP_CONNECT_TIMEOUT` (6), `RAG_MCP_TOOL_TIMEOUT` (30), `RAG_MCP_MAX_TOOLS` (64), `RAG_MCP_CATALOG_TTL_SECONDS` (1800), `RAG_MCP_SEMANTIC_TOOLS` (true), `MCP_ALLOW_LOOPBACK`, `MCP_GLOBAL_CONCURRENCY`, `MCP_BULKHEAD_TIMEOUT_SECONDS` | |
| Rate limiting | `RATE_LIMIT_ENABLED` (true), `RATE_LIMIT_CHAT_PER_MIN` (30), `RATE_LIMIT_AUTH_PER_MIN` (10), `RATE_LIMIT_MAX_CONCURRENT_STREAMS`, `RATE_LIMIT_STORAGE_URI` (`memory://`) | |
| Platform | `APP_ENV`, `CORS_ALLOWED_ORIGINS` (`http://localhost:3000`), `STREAM_LEASE_TTL_SECONDS`, `OUTBOX_MAX_ATTEMPTS` | |

---

## 11. Testing

49 test files under `tests/` (~745 `test_` functions at time of writing). Three
runners, matching CI exactly (`.github/workflows/tests.yml`):

```bash
cd backend
uv run python -m unittest discover -s tests -v      # unit suites (DB-free fakes)
uv run pytest -q tests/characterization             # characterization + defect regressions
# Real-Postgres integration (needs pgvector; CI runs the 4 modules below):
RUN_DB_TESTS=1 uv run python -m unittest \
  tests.test_integration_workspace_isolation tests.test_ai_gateway_credits \
  tests.test_semantic_cache tests.test_rag_postgres_integration -v
uv run python -c "from main import app; print('app ok')"   # import check
```

| Suite | What it pins |
|---|---|
| `tests/test_workspace_scope_matrix.py`, `test_conversation_scope.py`, `test_integration_workspace_isolation.py` | Cross-tenant/workspace isolation, revocation matrix |
| `test_guardrails.py`, `test_rag_guardrails.py`, `test_pure_social_preflight.py` | Input refusal / output PII policy, provider-free social turns |
| `test_grounding.py`, `test_structured_outputs.py`, `test_tool_args.py`, `test_tool_execution_boundary.py` | `AnswerDraft`/typed-decision contracts, tool-arg validation, quotas |
| `test_ai_gateway_credits.py`, `test_credits_integrity.py`, `test_token_accounting.py`, `test_gateway_single_default.py` | Reserve/settle, ledger integrity, single-default-gateway invariant |
| `test_semantic_cache.py` | Per-user keying, watermark staleness, scope isolation |
| `test_mcp_*.py`, `test_rate_limiting.py`, `test_safe_errors.py`, `test_sql_tool.py` | MCP client/gateway/redirects/config, limits, error mapping, sqlglot tool |
| `tests/characterization/` | Frozen-behavior fixtures + known-defect regressions — see its [README](tests/characterization/README.md) |

Note: `unittest discover` imports the characterization modules but runs **zero**
of their tests (they need pytest machinery) — that is why CI has the separate
pytest step. `JWT_SECRET_KEY` must be set (any value) for the credential/crypto
tests; CI uses a throwaway CI-only value.

---

## 12. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Startup `ValueError` on embedding dimensions | `RAG_EMBEDDING_DIMENSIONS` ≠ `VECTOR_DIMENSION` — align both (4096) and the DB column; see `docs/vector-index-migration.md` |
| Chat `GatewayError`, no model served | No eligible DB-configured model for the task — Platform Admin → AI Gateways: register gateway+model, set default/org chain. There is no env fallback |
| `402 AiCreditsExhausted` | Member budget ≤ 0 or below the per-attempt estimate — org super-admin raises allocation; check `ai_credit_usage` for the period |
| `429` | slowapi windows (chat 30/min/user default) — honor `Retry-After`; multi-instance needs `RATE_LIMIT_STORAGE_URI=redis://…` |
| Answers ignore newly uploaded docs | Version not `available` (worker/lifecycle), or asked in the wrong scope (global vs workspace), or cache served a pre-upload answer — watermark should stale it; `RAG_CACHE_BYPASS=true` forces misses |
| Eval results suspiciously perfect | Backend ran without `RAG_CACHE_BYPASS=true` — repeats were cache hits |
| Module import error `No module named 'pytest'` | `uv sync` installs the dev group; plain `pip install` of runtime deps does not |

System-level context: [root README](../README.md) ·
Worker: [document_service/README.md](../document_service/README.md) ·
Evaluation: [evaluation/README.md](../evaluation/README.md)
