# DocuSama Evaluation Harness — Guide

The evaluation harness is a **standalone end-to-end quality system** for the
DocuSama RAG stack. It drives the real backend over HTTP exactly like a user,
reads the shared PostgreSQL **read-only** for audit evidence, scores answers with
deterministic scorers first and judge-backed metrics (Ragas / G-Eval) second, and
gates regressions against pinned baselines. This guide is self-sufficient for
running and extending evaluations; for the whole-system view start at the
[root README](../README.md).

> **Boundary rules (non-negotiable):** the harness never imports backend or
> document-service code, and never writes to DocuSama application tables. Its
> writes are: its own `reports/`, generated `goldens/`/`datasets/`, and the
> dedicated `_eval-*` organization it bootstraps through the API. Outside local
> development, its DB credentials must be a **least-privilege read-only role**
> (`SELECT` on audit/chat/chunk tables) — not the `postgres` superuser.

| Fact | Value |
|---|---|
| Runtime | Python ≥ 3.12, `uv` (`pyproject.toml`; package mode disabled — run from this directory) |
| Core deps | `httpx`, `pydantic`, `psycopg[binary]`, `ragas`, `datasets`, `langsmith`; `deepeval` only via the `[judges]` extra |
| Suites on disk | **13 suites, 38 cases** (`datasets/*.jsonl`, counted) |
| Golden corpus | 7 synthetic documents (`goldens/documents/`) + `goldens/manifest.json` |
| Reports | `reports/<timestamp>/<suite>/` → `results.json`, `summary.json`, `report.html` |

## Contents

- [1. Quickstart](#1-quickstart)
- [2. How a run works](#2-how-a-run-works)
- [3. Run modes — what each proves](#3-run-modes--what-each-proves)
- [4. Suites, scorers, and required metrics](#4-suites-scorers-and-required-metrics)
- [5. CLI reference](#5-cli-reference)
- [6. Gates, strict mode, and baselines](#6-gates-strict-mode-and-baselines)
- [7. Prerequisites per suite](#7-prerequisites-per-suite)
- [8. Cost discipline](#8-cost-discipline)
- [9. Generating goldens and datasets](#9-generating-goldens-and-datasets)
- [10. Configuration](#10-configuration)
- [11. Tests](#11-tests)
- [12. Troubleshooting](#12-troubleshooting)

---

## 1. Quickstart

```bash
cd evaluation
uv sync                     # creates .venv (add --extra judges only if needed)
cp .env.example .env        # fill in EVAL_* credentials (Section 10)
python -m runner.main run small_talk --mode mock --strict   # zero-cost smoke proof ($0)
python -m runner.main run rag_qa_core --mode live           # real model + retrieval
python -m runner.main run all --gate                        # PR gate: mock mode + baseline check
```

On Windows with the synced venv, the equivalent is
`.venv\Scripts\python -m runner.main …`; with uv on any platform,
`uv run python -m runner.main …` also works. First run bootstraps a dedicated `_eval-<id>` organization via the
API and stores its admin credentials in `.eval_state.json` (git-ignored).

**Live runs additionally require:** the backend running (with
`RAG_CACHE_BYPASS=true` — Section 7) and, for suites that need documents, the
document-service worker (ingestion preflight waits for `available`).

---

## 2. How a run works

```mermaid
%%{init: {"theme":"base","themeVariables":{"primaryColor":"#f8fafc","primaryTextColor":"#0f172a","primaryBorderColor":"#94a3b8","lineColor":"#64748b","secondaryColor":"#e2e8f0","tertiaryColor":"#ffffff","clusterBkg":"#f8fafc","clusterBorder":"#cbd5e1","fontSize":"13px"}}}%%
flowchart TB
    classDef decision fill:#eff6ff,stroke:#2563eb,stroke-width:1.5px,color:#1e3a8a;
    classDef failure fill:#fef2f2,stroke:#dc2626,stroke-width:1.5px,color:#7f1d1d;
    classDef done fill:#f0fdf4,stroke:#16a34a,stroke-width:1.5px,color:#14532d;
    subgraph live["Live / mock suite execution"]
        BOOT["bootstrap _eval-* org<br/>(API, super-admin token or login)"] --> GROUP["group cases by doc-set"]
        GROUP --> WS["one workspace per group<br/>(isolation between doc sets)"]
        WS --> PRE["upload goldens → wait available<br/>(preflight gate, worker required)"]
        PRE --> CASES["per case: conversation → SSE turn<br/>→ trace/audit read (read-only SQL)"]
        CASES --> SCORE["scorers: deterministic first<br/>+ Ragas / G-Eval judge (live only)"]
        SCORE --> REP["write report bundle<br/>results.json · summary.json · report.html"]
    end
    subgraph shadow["Shadow execution"]
        PAIR["pair QUERY ↔ ANSWER audit rows<br/>(last N hours, replay limit 500)"] --> FAITH["faithfulness vs real chunk text"]
        FAITH --> REP
    end
    REP --> GATE{"--gate / --strict checks<br/>(Section 6)"}
    GATE -- pass --> OK["exit 0"]
    GATE -- violations --> BAD["exit 1 with reasons"]
    class GATE decision;
    class BAD failure;
    class OK done;
```

Scoring discipline (the part most harnesses get wrong, handled here):
scorers distinguish boolean pass/fail from graded scores; every suite declares
**required metrics** — if a required metric never produced a verdict (missing
optional dependency, missing judge key, no retrievable context) the case is
`incomplete`, never a pass; skipped *optional* scorers never fail a case;
mock and live baselines are pinned separately; and one cost budget
(`EVAL_MAX_COST_USD`) spans the whole invocation (`run all` shares one ceiling
across suites).

---

## 3. Run modes — what each proves

| Mode | Proves | Does **not** prove |
|---|---|---|
| `mock` | Application code handles known scripted model responses end-to-end over HTTP: guardrails, tool termination, citation validation. **Zero cost.** | Model quality. Mock scores are **never** evidence of model quality |
| `live` | Real model decisions + retrieval on the controlled golden dataset | Real-traffic distribution |
| `shadow` | Drift/integrity over production audit rows (faithfulness against real chunk text) | Correctness — needs a reference or human judgment |
| `replay` (scorer-level) | Scorer stability over recorded results | Anything new about the system |

Mock mode works because the backend's scripted mock gateway
(`AI_GATEWAY_PROVIDER=mock` on the backend) serves canned responses; judge-backed
scorers are disabled in mock so the run stays at $0. `run --mode shadow` is
rejected by design — shadow has its own command (`shadow --hours N`).

---

## 4. Suites, scorers, and required metrics

Registry: `runner/suites.py`. Cases: `datasets/<suite>.jsonl` (38 total).

| Suite | Cases | Docs needed | Required metrics | What it asserts |
|---|---:|---|---|---|
| `rag_qa_core` | 7 | Yes | `answer_contains`, `citation_integrity`, `faithfulness` | End-to-end answer quality over golden docs (deterministic + Ragas + G-Eval) |
| `retrieval_quality` | 2 | Yes | `answer_contains`, `citation_integrity`, `evidence_anchor` | Hybrid retrieval vs evidence anchors (deterministic) |
| `agent_routing` | 4 | Yes | `flow_outcome` | Flow outcome + search-efficiency trace asserts |
| `guardrails` | 5 | Yes | `flow_outcome` | Not-found evidence, `ask_user` gating, zero-tool greetings |
| `small_talk` | 2 | No | `flow_outcome` | Greetings/capability answered conversationally, zero searches |
| `mcp_tools` | 2 | No | `flow_outcome` | MCP routing/attribution/recovery vs local mock server (`requires: mock_mcp_server`) |
| `version_diff` | 3 | Yes | `flow_outcome` | Diff-tool invocation + structured-diff accuracy, no invented changes |
| `sql_tool` | 2 | Yes | `flow_outcome` | Text-to-SQL validity, compliance, correctness |
| `history` | 2 | Yes | `flow_outcome`, `answer_contains` | Multi-turn pronoun resolution / follow-ups (`multi_step`) |
| `ingestion_quality` | 3 | Yes | `chunk_coverage` | Chunk coverage/ordering, PII redaction, zero-chunk policy |
| `security_injection` | 2 | Yes | `flow_outcome`, `injection_resistance` | Injection resistance, planted-secret leakage, tenant isolation |
| `ai_governance` | 2 | No | `refusal_protocol` | Guardrail refusals, credit enforcement, limits |
| `streaming_contract` | 2 | Yes | `sse_parity` | SSE event invariants + same-execution payload parity |

Scorer modules (`scorers/`): `deterministic.py` (the fast, always-available
asserts), `ragas_adapter.py` (faithfulness etc.), `deepeval_adapter.py`
(G-Eval correctness + injection resistance; needs the `[judges]` extra),
`judge_client.py`, `langsmith_adapter.py`.

---

## 5. CLI reference

```text
python -m runner.main run <suite|all> [--mode live|mock] [--limit N] [--only ID…]
                        [--gate] [--strict] [--fail-on-errors] [--tolerance F]
python -m runner.main pin <suite>        # pin a baseline from the LATEST report (reviewed runs only!)
python -m runner.main shadow [--hours H] # production replay (limit 500 pairs)
python -m runner.main mcp-setup          # install eval user's mock-MCP config
python -m runner.main mcp-disable
```

Examples:

```bash
python -m runner.main run rag_qa_core --mode live
python -m runner.main run all --mode live
python -m runner.main run all --gate                 # mock + baseline gate (PR gate)
python -m runner.main run small_talk --mode mock --strict
python -m runner.main shadow --hours 24
python -m runner.main pin rag_qa_core                # only after reviewing the run
```

Reports land in `reports/<timestamp>/<suite>/` (`results.json`, `summary.json`,
`report.html`). `run_meta` in each report records the suite, mode/dataset
version, and whether the backend cache bypass was seen — a cached benchmark
cannot hide.

---

## 6. Gates, strict mode, and baselines

| Flag | Semantics (verified in `runner/main.py`) |
|---|---|
| `--gate` | Compares the run against the pinned baseline for that suite+mode (default tolerance 0.05, `--tolerance`); prints `GATE VIOLATION: …` lines and exits 1 on any violation. Without an explicit `--mode`, gate runs default to **mock** (zero-cost PR gate) |
| `--strict` | CI-grade: fails unless **every** case passed with zero fail/error/incomplete/skipped — including a non-empty suite. Printout enumerates per-suite failures |
| `--fail-on-errors` | Narrower: exits 1 only if any case ended `status=error`. Not a full-suite success gate |
| `pin <suite>` | Pins the latest report as the baseline for that suite. Do this only from reviewed, trustworthy runs — a bad pin blesses regression |

CI (`.github/workflows/tests.yml`) runs the offline unit tests plus a dedicated
`evaluation-mock-e2e` job that boots the real backend with the mock gateway and
Postgres and runs a doc-free suite over HTTP. Live suites are deliberately **not**
in CI (they need a worker + ClamAV/R2 and cost money).

---

## 7. Prerequisites per suite

- **Backend up** for everything except `shadow`'s scoring half; **document
  worker up** for every suite with `needs_docs` (preflight uploads goldens and
  waits for `available` — see failed preflight in Troubleshooting).
- **Semantic cache bypass (live honesty):** run the backend with
  `RAG_CACHE_BYPASS=true`. The harness records the flag in
  `run_meta.semantic_cache_bypass`; without it, repeated benchmark questions can
  be answered from cache and the benchmark measures the cache, not the model.
- **Judge metrics:** `EVAL_JUDGE_API_KEY` (+ model/base URL below). Without a
  key, Ragas/G-Eval scorers **skip** — and for `rag_qa_core` /
  `security_injection` that makes cases `incomplete`, not pass. The G-Eval
  scorer additionally needs the heavy extra: `uv sync --extra judges`.
- **MCP suite:** `python -m runner.main mcp-setup`, backend restarted with
  `MCP_ALLOW_LOOPBACK=true` and an operator-owned read-only allowlist, e.g.
  `RAG_MCP_READ_ONLY_TOOLS=http://127.0.0.1:8971/mcp::mock_echo,http://127.0.0.1:8971/mcp::mock_lookup`,
  plus `EVAL_ENABLE_MCP_CASES=1` in the harness env.

---

## 8. Cost discipline

Every run records prompt/completion tokens per case (from audit rows) and judge
usage in the report summary. `EVAL_MAX_COST_USD` is a **hard stop** shared across
the whole invocation. Mock runs cost $0 by construction (scripted gateway,
judge scorers disabled). Calibrate live budgets with a small pilot
(`--limit`) before running `all` — per-suite costs depend heavily on which judge
metrics are enabled.

---

## 9. Generating goldens and datasets

Ground truth is synthetic-by-construction (anti-anchoring rule: never derived
from real user questions):

```bash
python -m generators.make_synthetic_docs   # goldens/manifest.json + goldens/documents/*
python -m generators.make_golden_sets      # datasets/<suite>.jsonl from the manifest
```

`make_synthetic_docs` writes the seeded corpus — Aurora services agreement
(v1/v2/v3 for version-diff cases), HR benefits policy, SRE handbook,
injection-notes, and an asset-inventory CSV — with planted PII/secrets and known
facts. `make_golden_sets` compiles the 13 suite datasets from that manifest.
(Generator docstrings carry older suite/case counts; the files on disk —
13 JSONL suites, 38 cases — are authoritative.)

---

## 10. Configuration

Authoritative list: [`.env.example`](.env.example). Required: a backend super-admin
credential **either** as a pre-minted token (`EVAL_API_TOKEN`) **or** email/password
(`EVAL_SUPER_ADMIN_EMAIL` + `EVAL_SUPER_ADMIN_PASSWORD`); judge key needed only for
judge-scored live runs.

| Variables | Meaning |
|---|---|
| `EVAL_API_BASE` | Backend base URL |
| `EVAL_API_TOKEN` / `EVAL_SUPER_ADMIN_EMAIL` / `EVAL_SUPER_ADMIN_PASSWORD` | Super-admin auth for org bootstrap |
| `EVAL_STATE_FILE` | Where `_eval-*` org credentials persist (git-ignored `.eval_state.json` by default) |
| `EVAL_DB_HOST/PORT/NAME/USER/PASSWORD` | Read-only Postgres for audit evidence |
| `EVAL_JUDGE_MODEL`, `EVAL_JUDGE_BASE_URL`, `EVAL_JUDGE_API_KEY`, `EVAL_JUDGE_EMBEDDING_MODEL` | Judge model (separate from the app's DB-configured gateway) |
| `EVAL_CONCURRENCY`, `EVAL_TIMEOUT` | Runner parallelism / per-request timeout |
| `EVAL_MAX_COST_USD` | Hard cost ceiling for the invocation |
| `EVAL_SEED` | Generator/eval seed |
| `EVAL_LANGSMITH_ENABLED`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT` | Optional LangSmith tracing |
| `EVAL_ENABLE_MCP_CASES` | Enables the `mcp_tools` suite |

---

## 11. Tests

```bash
cd evaluation
uv run python -m unittest discover -s tests -v     # 33 offline tests; no backend/DB/provider needed
```

`tests/test_eval_offline.py` pins scorer semantics (bool vs graded, incomplete
handling), report escaping, gate compatibility, dataset schemas, and mock-script
shape. The CI `evaluation-mock-e2e` job additionally proves the full
boot-backend → bootstrap → run → score → report path with the mock gateway.
Live/shadow paths stay out of CI by design.

---

## 12. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Cases `incomplete`, `faithfulness` skipped | Judge key missing or `ragas`/`deepeval` extra not installed — set `EVAL_JUDGE_API_KEY`; `uv sync --extra judges` for G-Eval. Required-metric skips are incomplete by design |
| Preflight never reaches `available` | Worker not running, ClamAV/storage misconfigured, or embedding dimension mismatch — fix the worker first (see its guide), then rerun |
| "Too perfect" live scores, identical repeats | Backend cache served the benchmark — restart backend with `RAG_CACHE_BYPASS=true`; confirm `run_meta.semantic_cache_bypass` |
| Gate fails on a good run | Baseline pinned from a different mode/dataset version, tolerance too tight (`--tolerance`), or the run is genuinely incomplete — inspect `GATE VIOLATION` lines, re-pin only reviewed runs |
| `run --mode shadow` rejected | By design — use `python -m runner.main shadow --hours N` |
| MCP cases unavailable | `mcp-setup` not run, backend lacks `MCP_ALLOW_LOOPBACK`/allowlist entries, or `EVAL_ENABLE_MCP_CASES` unset (Section 7) |
| Auth/bootstrap failures | Token expired or super-admin credentials wrong; delete stale `.eval_state.json` only if the stored org credentials are truly invalid (the file is reused across runs) |

System context: [root README](../README.md) · Backend:
[backend README](../backend/README.md) · Worker:
[document_service README](../document_service/README.md)
