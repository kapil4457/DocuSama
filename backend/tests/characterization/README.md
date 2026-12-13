# Characterization & Known-Defect Regression Tests

This package **pins current backend behavior** and encodes confirmed defects as
regression tests, so migration and refactor work can prove — mechanically —
that call shapes, deterministic surfaces, and safety properties did not change
(or changed only where a fix was intended). It is fully additive: nothing here
modifies production behavior. The only file touched outside `backend/tests/`
is `backend/pyproject.toml` (+ `uv.lock`), which gained `pytest` as a *dev*
dependency so the suite runs from `backend/`.

For the whole-system view start at the [root README](../../../README.md); for
the backend test strategy overall see the [backend guide](../../README.md#11-testing).

## Contents

- [1. Where this package sits](#1-where-this-package-sits)
- [2. File inventory](#2-file-inventory)
- [3. Running](#3-running)
- [4. Live baselines (`RUN_DB_TESTS=1`, read-only)](#4-live-baselines-run_db_tests1-read-only)
- [5. Ownership mapping](#5-ownership-mapping)
- [6. Deferred defect tests (DB / orchestration bound)](#6-deferred-defect-tests-db--orchestration-bound)
- [7. Operator inventory before migration work](#7-operator-inventory-before-migration-work)

---

## 1. Where this package sits

The backend has three test layers, all wired into CI
(`.github/workflows/tests.yml`, jobs `backend`):

```mermaid
%%{init: {"theme":"base","themeVariables":{"primaryColor":"#f8fafc","primaryTextColor":"#0f172a","primaryBorderColor":"#94a3b8","lineColor":"#64748b","secondaryColor":"#e2e8f0","tertiaryColor":"#ffffff","clusterBkg":"#f8fafc","clusterBorder":"#cbd5e1","fontSize":"13px"}}}%%
flowchart TB
    subgraph l1["Layer 1 — unittest suites (tests/)"]
        U["DB-free unit tests with fake gateways/sessions<br/>uv run python -m unittest discover -s tests -v"]
    end
    subgraph l2["Layer 2 — this package (tests/characterization/)"]
        C["pytest-only machinery: parametrize, monkeypatch,<br/>strict xfail regressions, telemetry baselines<br/>uv run pytest -q tests/characterization"]
    end
    subgraph l3["Layer 3 — real-Postgres integration (RUN_DB_TESTS=1)"]
        I["workspace isolation · gateway credits ·<br/>semantic cache · RAG Postgres (4 named modules)"]
    end
    U -. "discover imports characterization modules<br/>but runs 0 of their tests — hence the pytest step" .-> C
    L1 --> SHIP["CI green gate on push/PR to main"]
    C --> SHIP
    I --> SHIP
```

> **Why two runners?** `unittest discover` imports these modules but silently
> runs zero tests — the baseline scenarios use `parametrize`/`monkeypatch` and
> the defect regressions rely on `xfail(strict=True)`. The explicit pytest step
> in CI is what actually executes this package.

The pre-existing files under `backend/tests/` are real application tests and are
not superseded by anything here. Heuristic scenario tests that once froze
keyword gates were rewritten with the typed model-I/O migration: routing is a
strict `TurnDecision`, final answers are evidence-bound `AnswerDraft` blocks,
and capability/inventory presentation contracts render in code — the fixtures
below pin the typed behavior, not the retired keyword matchers.

---

## 2. File inventory

| File | What it is |
|---|---|
| `telemetry.py` | **Reference tooling.** Turn telemetry harness: provider attempts (completions + embeddings, with task/model/status/tokens/latency), DB-session and MCP-client counters, per-stage wall time, JSON baselines with reproducibility comparison |
| `scenarios.py` | **Reference tooling.** The nine representative turn shapes — document-only, follow-up, compound, MCP, hybrid, version diff, cache hit, cancellation, provider failure — as reproducible scripted traces |
| `test_telemetry_harness.py` | Harness self-tests: counts, statuses, thread safety, baseline round-trip. Mostly verifies the instrumentation itself — except `provider_failure`, which drives the real `complete_with_resilience` retry engine |
| `test_baseline_scenarios.py` | **Reproducibility gate:** every scenario runs twice and must be identical modulo latency; pins current call shapes (compound N+3 completions, per-item diff embeddings, exact-hit probe embedding, 9/3 provider attempts) |
| `test_routing_and_citation_regexes.py` | **Real unit tests.** Frozen fixtures for the deterministic surfaces that remain after the typed-I/O migration: lexical MCP ranking, markdown whitespace cleanup, bounded ingestion metadata |
| `test_validation_regex_bounds.py` | **Real unit tests.** Bounds/false-positive fixtures for the kept deterministic validation/PII/security regexes and the Pydantic validators |
| `test_known_defect_regressions.py` | **Real regression tests** against production code (`_validate_scope`, `McpServerClient._post`, `semantic_cache.lookup`, `global_exception_handler`, …) asserting the *desired* behavior for confirmed defects. Chat-scope membership, MCP redirect, per-user cache keying, and safe-error fixes have landed and their markers are gone (no active `xfail` markers remain at time of writing) |

Rule of thumb: files named `test_routing_*`, `test_validation_*`, and
`test_known_defect_*` guard production behavior; `telemetry.py` / `scenarios.py`
and their tests are measurement infrastructure so later work can prove
call-count improvements against a reproducible baseline.

---

## 3. Running

```powershell
cd backend
.venv\Scripts\python.exe -m pytest -q                          # full pytest-visible suite (green gate)
.venv\Scripts\python.exe -m pytest -q tests\characterization   # this package only
```

Equivalent with uv (what CI uses):

```bash
cd backend
uv run pytest -q tests/characterization
```

Known-defect semantics: while a defect is open, its test carries
`xfail(strict=True)` — the suite stays green *because* the test fails as
expected. The moment a fix lands, the first green run becomes an **XPASS
failure**; remove the marker (and, where noted, the paired frozen fixture) in
that same fix commit. That tripwire is the point of the strict marker.

---

## 4. Live baselines (`RUN_DB_TESTS=1`, read-only)

The scripted scenarios replay recorded *shapes*. To capture live traces, wrap
the real seams with the same recorder — no production edits needed:

```python
from tests.characterization.telemetry import TurnTelemetry, RecordingGateway

tel = TurnTelemetry("live.document_only")
gateway = RecordingGateway(real_policy_gateway, tel)   # PolicyGateway seam
with tel.stage("agent.iteration.1"):
    gateway.complete(system=..., messages=..., max_tokens=..., ...)
tel.snapshot()  # -> TurnTrace; save_baseline(...) to commit a baseline artifact
```

Run live captures only against a snapshot/replica or a dedicated test
database, with `RUN_DB_TESTS=1` gating the DB-bound suites (same convention as
the `tests/test_rag_postgres_integration.py` family).

---

## 5. Ownership mapping

Which work area owns each defect class — kept here so xfail markers can stay
free of plan jargon:

| Area | Owner | Gate |
|---|---|---|
| Tenancy/isolation: chat scope, retrieval/SQL/diff/cache predicates, MCP redirect policy, safe error mapping, credit/upload integrity | Landed (see `tests/test_workspace_scope_matrix.py`, `tests/test_conversation_scope.py`, `tests/test_mcp_redirects.py`, `tests/test_safe_errors.py`, `tests/test_credits_integrity.py`, `tests/test_document_transitions.py`) | Real-Postgres cross-workspace + revocation matrix |
| AI runtime lifecycle: turn identity, per-conversation serialization, bounded executor, bridge ownership, absolute deadlines | Turn lifecycle work | Concurrency + cancellation + leak-count suite |
| Tool execution boundary: strict typed args, quotas, idempotency, MCP protocol hardening | Typed tool work | Fuzz + quota + replay suite |
| Model I/O contracts: typed decisions/answer drafts, regex migration shadow-parity against the frozen corpus | Structured-output migration | Schema/invalid-output matrix, no-invented-evidence |
| Retrieval/cache/grounding: cache-key redesign, one retrieval path, claim-level grounding | Cache/retrieval redesign | Scope matrix, cache isolation/freshness, recall/nDCG |
| Cost/latency: batched embeddings, merged compound planning, whole-turn budgets, resilience taxonomy | Batching/accounting optimization | Call-count + p95 gates vs the baselines above |

---

## 6. Deferred defect tests (DB / orchestration bound)

Not provable DB-free; each belongs to the `RUN_DB_TESTS=1` suite of the work
that fixes it, listed here so the coverage claim stays honest:

- Turn identity / per-conversation serialization; whole-turn deadlines.
- Direct-agentic bridge cleanup + cache-hit-before-join (leak counts).
- Unexpected exception bypasses failed-answer persistence; poisoned-session
  rollback in cache/history handlers.
- Compound/diff sequential amplification (superseded by the call-count gates).
- Credit migration cost loss, settlement double-subtract race, and
  deleted-user aggregates — landed in `tests/test_credits_integrity.py`;
  mark-safe/quarantine relationship, upload final URL, and storage
  commit-failure compensation — landed in `tests/test_document_transitions.py`;
  document-ready at-most-once publication (the transactional outbox
  implementation is future events/infra hardening work).
- Prewarm request-`db` capture (refactoring hazard); swallowed embedding
  failures/degraded diff caching; zero-token settlement and `unknown` model
  pricing (the estimated-usage/fail-closed policy is defined in
  `services/ai/credits/service.py`; implementation belongs to the gateway
  resilience work); compound exactly-one-non-empty shortcut.

---

## 7. Operator inventory before migration work

Inventory existing data that may already be affected. Run against a
snapshot/replica, never assume — recovery comes from backups/ledger evidence
only:

```sql
-- 1) Semantic-cache rows that may contain MCP/user-specific content.
--    The authorization work invalidated ambiguous rows; count them first.
SELECT count(*) FROM semantic_cache
WHERE response_payload::text ILIKE '%mcp%' OR response_payload::text ILIKE '%tool%';

-- 2) Legacy credit rows affected by the migration that drops cost_cents
--    — verify conversion against the ledger source BEFORE any further
--    migration runs.
SELECT count(*) FROM ai_credit_usage WHERE cost_cents IS NULL;
```
