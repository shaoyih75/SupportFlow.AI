"""Two different questions, for two different consumers:

    /health/live   is this process responding?      no → restart it
    /health/ready  should it receive traffic?       no → send requests elsewhere

Liveness checks no dependencies: restarting the API does not repair Redis or PostgreSQL.
"""

import logging

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from redis import Redis, RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.db.session import engine
from app.deps import get_redis

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/health", tags=["health"])


@router.get("")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/live")
def live() -> dict[str, str]:
    return {"status": "alive"}


def _database_up() -> bool:
    try:
        with engine.connect() as conn:
            conn.execute(text("SET LOCAL statement_timeout = '2s'"))
            conn.execute(text("SELECT 1"))
        return True
    except SQLAlchemyError as exc:
        logger.warning("readiness: database check failed: %s", exc)  # details go to the log only
        return False


def _redis_up(redis: Redis) -> bool:
    try:
        return bool(redis.ping())
    except RedisError as exc:
        logger.warning("readiness: redis check failed: %s", exc)
        return False


@router.get("/ready")
def ready(redis: Redis = Depends(get_redis)) -> JSONResponse:
    """Without PostgreSQL nothing works → 503. Without Redis most features still do (documents are
    read from PostgreSQL, tickets stay idempotent, only AI answers stop) → 200 "degraded"."""
    database, cache = _database_up(), _redis_up(redis)
    status = "unavailable" if not database else "ready" if cache else "degraded"
    return JSONResponse(
        status_code=200 if database else 503,
        content={
            "status": status,
            "database": "up" if database else "down",
            "redis": "up" if cache else "down",
        },
    )
