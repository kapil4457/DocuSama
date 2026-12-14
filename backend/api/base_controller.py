import asyncio
import hmac
import logging
import os

from fastapi import APIRouter, Request, Response, status
from services.base_service import run_all_health_checks

logger = logging.getLogger("app.api.health")

router = APIRouter(tags=["Health"])


def _health_timeout_seconds() -> float:
    try:
        return max(1.0, float(os.getenv("HEALTH_TIMEOUT_SECONDS", "10")))
    except ValueError:
        return 10.0


async def _checks_with_timeout(timeout: float | None = None):
    """Run the (blocking) dependency checks off the event loop with an
    absolute response deadline. The checks perform real DB/R2 I/O — an
    async endpoint that runs them inline stalls EVERY concurrent request
    and stream for the duration of the slowest dependency."""
    return await asyncio.wait_for(
        asyncio.to_thread(run_all_health_checks),
        timeout=timeout if timeout is not None else _health_timeout_seconds(),
    )


@router.get("/", status_code=status.HTTP_200_OK)
async def root():
    return {
        "service": "DocuSama API",
        "status": "running",
        "docs": "/docs",
    }


@router.get("/live", status_code=status.HTTP_200_OK)
async def live():
    """Liveness: the process is up and serving.

    Zero external I/O — this is the endpoint a keep-warm cron should hit
    (Render free tier): waking the instance must not pay DB/R2 round-trips,
    and a dependency outage must not get the instance restarted."""
    return {"status": "alive"}


def _readiness_authorized(request: Request) -> bool:
    """Readiness is dependency-probing and therefore a low-frequency,
    optionally protected endpoint: set READINESS_SECRET to require a
    matching X-Readiness-Secret header (constant-time compare). No secret
    configured = open (local development)."""
    secret = os.getenv("READINESS_SECRET", "").strip()
    if not secret:
        return True
    presented = request.headers.get("x-readiness-secret", "")
    return hmac.compare_digest(presented, secret)


@router.get("/ready", status_code=status.HTTP_200_OK)
async def ready(request: Request, response: Response):
    """Readiness: dependencies actually work (DB, migrations, publisher,
    storage). Bounded by HEALTH_TIMEOUT_SECONDS so a slow dependency
    degrades to a 503 instead of hanging the caller."""
    if not _readiness_authorized(request):
        response.status_code = status.HTTP_401_UNAUTHORIZED
        return {"status": "unauthorized"}

    try:
        is_healthy, checks = await _checks_with_timeout()
    except asyncio.TimeoutError:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {
            "status": "unhealthy",
            "checks": {},
            "detail": "dependency checks exceeded the health timeout",
        }
    if not is_healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {
        "status": "healthy" if is_healthy else "unhealthy",
        "checks": checks,
    }


@router.get("/health", status_code=status.HTTP_200_OK)
async def health_check(response: Response):
    """Full dependency health (legacy endpoint kept for compatibility).

    Same contract as /ready without the optional secret, and never
    blocking: the checks run on a worker thread under an absolute timeout
    (previously they ran inline in the event loop — a stalled R2/DB held
    every concurrent request hostage)."""
    try:
        is_healthy, checks = await _checks_with_timeout()
    except asyncio.TimeoutError:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {
            "status": "unhealthy",
            "checks": {},
            "detail": "dependency checks exceeded the health timeout",
        }
    if not is_healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {
        "status": "healthy" if is_healthy else "unhealthy",
        "checks": checks,
    }
