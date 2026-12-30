"""How this app connects to Redis. Everything that uses the client must expect RedisError:
Redis is a separate service and can be down at any moment."""

from redis import Redis
from redis.backoff import NoBackoff
from redis.retry import Retry

from app.config import REDIS_TIMEOUT_SECONDS, REDIS_URL


def create_redis(url: str = REDIS_URL) -> Redis:
    return Redis.from_url(
        url,
        decode_responses=True,  # str in, str out
        socket_connect_timeout=REDIS_TIMEOUT_SECONDS,
        socket_timeout=REDIS_TIMEOUT_SECONDS,
        # One immediate retry replaces a pooled connection that died when Redis restarted. The
        # library's default (several retries with growing pauses) would make an outage slow.
        retry=Retry(NoBackoff(), 1),
    )
