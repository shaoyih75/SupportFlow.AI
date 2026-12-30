"""Fixed-window rate limiting. The counter lives in Redis, so all API instances share one quota."""

from redis import Redis, RedisError

from app.errors import RateLimitedError, ServiceUnavailableError

# Redis runs a script without letting other commands in between. As two separate calls, a crash after
# INCR would leave a counter with no expiry, locking the user out forever. The expiry is set only by
# the first request: renewing it every time would keep the window open as long as requests arrive.
COUNT_REQUEST = """
local n = redis.call('INCR', KEYS[1])
if n == 1 then
    redis.call('EXPIRE', KEYS[1], ARGV[1])
end
return {n, redis.call('TTL', KEYS[1])}
"""


class RateLimiter:
    """At most `limit` requests per key in a window that starts with the first request. Rejected
    requests count too. A fixed window allows a burst around its boundary (the end of one window
    plus the start of the next); a sliding window would not, at a higher cost."""

    def __init__(self, redis: Redis, *, limit: int, window_seconds: int):
        self.redis = redis
        self.limit = limit
        self.window_seconds = window_seconds

    def check(self, key: str) -> None:
        try:
            count, ttl = self.redis.eval(COUNT_REQUEST, 1, key, self.window_seconds)
        except RedisError as exc:
            # Fail closed: without the counter we cannot tell whether an expensive call is allowed.
            # 503, not 429, because we do not know that the caller did anything wrong.
            raise ServiceUnavailableError(
                "RATE_LIMIT_UNAVAILABLE", "The assistant is temporarily unavailable. Try again shortly."
            ) from exc
        if count > self.limit:
            raise RateLimitedError(retry_after=max(1, ttl))
