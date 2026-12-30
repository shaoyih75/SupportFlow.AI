"""Cache-aside: look in Redis, on a miss read PostgreSQL and leave a copy for the next reader.

    HIT     the value came from Redis
    MISS    the value came from PostgreSQL and was stored in Redis
    BYPASS  Redis is unavailable; the value came from PostgreSQL

The cache is an optimization, so no Redis problem may ever fail the request. Permission checks run
before this code (app/deps.py): a key that contains the workspace id is not an access check.
"""

import logging
from collections.abc import Callable
from typing import Literal, TypeVar

from pydantic import BaseModel, ValidationError
from redis import Redis, RedisError

logger = logging.getLogger(__name__)

CacheStatus = Literal["HIT", "MISS", "BYPASS"]
M = TypeVar("M", bound=BaseModel)


class ModelCache:
    def __init__(self, redis: Redis, *, ttl_seconds: int):
        self.redis = redis
        self.ttl_seconds = ttl_seconds

    def read_through(self, key: str, model: type[M], load: Callable[[], M]) -> tuple[M, CacheStatus]:
        # No PING first: it costs a round trip, and Redis can still fail right after answering it.
        try:
            raw = self.redis.get(key)
        except RedisError as exc:
            logger.warning("cache read failed, using PostgreSQL: %s", exc)
            return load(), "BYPASS"  # and no write attempt: that would only wait for a second timeout

        if raw is not None:
            try:
                return model.model_validate_json(raw), "HIT"
            except ValidationError:
                logger.warning("ignoring %s: cached by a version with different fields", key)

        value = load()  # raises NotFoundError for a missing row, so a 404 is never cached
        try:
            self.redis.set(key, value.model_dump_json(), ex=self.ttl_seconds)
        except RedisError as exc:
            logger.warning("cache write failed: %s", exc)
            return value, "BYPASS"
        return value, "MISS"

    def invalidate(self, key: str) -> None:
        """Call AFTER the transaction commits. Not a strict guarantee: a reader that loaded the old
        row just before the commit can still store it just after this delete, and the delete itself
        can fail. In both cases the TTL limits how long the old value lives."""
        try:
            self.redis.delete(key)
        except RedisError as exc:
            logger.warning("cache invalidation failed for %s, stale until its TTL: %s", key, exc)
