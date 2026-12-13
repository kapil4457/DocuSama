"""AI-credit ledger writes for INGESTION spend.

The document_service worker performs the embedding calls that ingest a
document — that spend belongs to the uploader's credit balance and must
appear in the org's billing rollup alongside response-generation spend.

Boundary: this module writes to the SHARED `ai_credit_usage` table via raw
SQL — the worker never imports backend code; the schema is the contract.
Pricing is read from the shared `ai_model_catalog` table (same DB, same
provider:model semantics as the backend), TTL-cached, with hardcoded
fallbacks only when the catalog is unreachable. Callers must invoke
``record_ingestion_usage`` only after the ingestion has completed
successfully (see IngestionPipeline.run_worker_once) so retries and
lost-lease attempts are never double-charged.

Attribution: the uploader is the version's createdBy (whoever registered the
document consumes the embedding spend). task='ingestion' distinguishes these
rows from response-generation rows in every stat/query.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from datetime import UTC, datetime

from document_service.database import engine
from sqlalchemy import text

logger = logging.getLogger("document_service.credits")

_FALLBACK_INPUT_PER_M = 0.50
_FALLBACK_OUTPUT_PER_M = 1.50
_price_cache: tuple[float, dict] | None = None  # (loaded_at_monotonic, {key: {input, output}})
_PRICE_TTL = 60.0
_price_lock = threading.Lock()


def _db_prices() -> dict:
    """Read prices from the shared ai_model_catalog (same DB). TTL-cached.

    Failures are logged and negative-cached for the TTL so a broken catalog
    is not hammered once per document while prices silently fall back.
    """
    global _price_cache
    now = time.monotonic()
    if _price_cache and now - _price_cache[0] < _PRICE_TTL:
        return _price_cache[1]
    with _price_lock:
        # Re-check inside the lock: another thread may have just loaded it.
        now = time.monotonic()
        if _price_cache and now - _price_cache[0] < _PRICE_TTL:
            return _price_cache[1]
        try:
            with engine.connect() as conn:
                # Backend schema: provider name lives on ai_gateway_registry
                # (ai_model_catalog has no `provider` column) — same JOIN as
                # backend services/ai/credits/pricing.py.
                rows = conn.execute(text(
                    'SELECT c.model, g.name AS provider, '
                    'c."input_per_m", c."output_per_m" '
                    'FROM ai_model_catalog c '
                    'JOIN ai_gateway_registry g ON g.id = c.gateway_id '
                    'WHERE c.active = TRUE '
                    'ORDER BY g.name, c.model'
                )).fetchall()
                table = {}
                bare: dict[str, dict] = {}
                ambiguous: set[str] = set()
                for model, provider, inp, outp in rows:
                    entry = {}
                    if inp is not None:
                        entry["input"] = float(inp)
                    if outp is not None:
                        entry["output"] = float(outp)
                    table[f"{provider}:{model}"] = entry
                    # Bare-model fallback only when unambiguous across providers.
                    if model in ambiguous:
                        continue
                    if model in bare and bare[model] is not entry and bare[model] != entry:
                        ambiguous.add(model)
                        bare.pop(model, None)
                    else:
                        bare[model] = entry
                table.update(bare)
                _price_cache = (now, table)
                return table
        except Exception:
            logger.exception("ai_model_catalog price lookup failed; using fallback prices")
            _price_cache = (now, {})
            return {}


def cost_micros(provider: str, model: str, prompt_tokens: int, completion_tokens: int) -> int:
    """Exact integer math: cost in micro-dollars = price_per_1M x tokens.
    Prices from the DB catalog (same shared DB), fallback to conservative defaults."""
    table = _db_prices()
    entry = table.get(f"{provider}:{model}") or table.get(model) or {}
    return int(round(float(entry.get("input", _FALLBACK_INPUT_PER_M)) * (prompt_tokens or 0)
                     + float(entry.get("output", _FALLBACK_OUTPUT_PER_M)) * (completion_tokens or 0)))


def current_period(now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    return f"{now.year:04d}-{now.month:02d}"


def record_ingestion_usage(
    *,
    organization_id: uuid.UUID,
    workspace_id: uuid.UUID | None,
    version_id: uuid.UUID,
    provider: str,
    model: str,
    prompt_tokens: int,
) -> None:
    """Write one ledger row for this document's embedding spend, attributed to
    the uploader (document_versions.createdBy). Best-effort: a ledger failure
    must never fail the ingestion."""
    if not organization_id or int(prompt_tokens or 0) <= 0:
        return
    try:
        with engine.begin() as conn:
            owner_row = conn.execute(
                text('SELECT "createdBy" FROM document_versions WHERE "versionId" = :vid'),
                {"vid": str(version_id)},
            ).first()
            uploader = owner_row[0] if owner_row else None
            if uploader is None:
                logger.warning("No uploader found for version %s; ingestion spend not ledgered", version_id)
                return
            conn.execute(text("""
            INSERT INTO ai_credit_usage
                (id, organization_id, user_id, period, task, provider, model,
                 prompt_tokens, completion_tokens, cost_micros, failed,
                 "createdAt", "createdBy", "modifiedAt", "modifiedBy")
            VALUES
                (gen_random_uuid(), :org, :user, :period, 'ingestion', :provider, :model,
                 :prompt_tokens, 0, :cost_micros, FALSE,
                 NOW(), :user, NOW(), :user)
        """), {
                "org": str(organization_id),
                "user": str(uploader),
                "period": current_period(),
                "provider": provider or "unknown",
                "model": model or "unknown",
                "prompt_tokens": int(prompt_tokens),
                "cost_micros": cost_micros(provider, model, int(prompt_tokens), 0),
            })
    except Exception as exc:  # noqa: BLE001
        logger.error("Ingestion credit ledger write FAILED: %s", exc)
