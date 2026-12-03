"""Health endpoints, mounted outside ``/api/v1``.

``/health/live`` checks only that the event loop responds and calls no
dependency. ``/health/ready`` returns 503 when a required dependency fails.
PostgreSQL is always required. Redis is required only by the WebSocket gateway:
the API reports its loss as ``degraded`` and stays in service, because core
reads and writes remain valid without it. Metrics are served separately by
``app.api.metrics``.

Design: TECHNICAL_DESIGN.md Section 13.3.
"""

import asyncio
from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Request, Response
from sqlalchemy import text

from app.core.metrics import REDIS_OPERATION_FAILURES

# Both checks run at once and finish inside the 3-second probe timeout.
_CHECK_TIMEOUT_SECONDS = 2


def create_router(*, redis_required: bool) -> APIRouter:
    router = APIRouter(prefix="/health", tags=["health"])

    @router.get("/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @router.get("/ready")
    async def ready(request: Request, response: Response) -> dict:
        database, redis = await asyncio.gather(
            _result(_check_db, request), _result(_check_redis, request)
        )
        if redis != "ok":
            REDIS_OPERATION_FAILURES.labels("health_ping").inc()
        if database != "ok" or (redis_required and redis != "ok"):
            response.status_code = 503
            status = "unavailable"
        else:
            status = "ok" if redis == "ok" else "degraded"
        return {"status": status, "checks": {"database": database, "redis": redis}}

    return router


async def _result(check: Callable[[Request], Awaitable[None]], request: Request) -> str:
    try:
        await asyncio.wait_for(check(request), timeout=_CHECK_TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001 - report any dependency failure
        return f"error: {type(exc).__name__}"
    return "ok"


async def _check_db(request: Request) -> None:
    async with request.app.state.engine.connect() as conn:
        await conn.execute(text("SELECT 1"))


async def _check_redis(request: Request) -> None:
    await request.app.state.redis.ping()
