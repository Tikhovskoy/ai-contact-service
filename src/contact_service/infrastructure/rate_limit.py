"""Адаптеры fixed-window rate limit для памяти и Redis."""

import asyncio
import math
import time
from collections.abc import Awaitable, Callable
from typing import Any, cast

from redis.asyncio import Redis
from redis.exceptions import RedisError

from contact_service.domain.models import RateLimitExceeded, RateLimitUnavailable

REDIS_SCRIPT = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
local ttl = redis.call('TTL', KEYS[1])
return {count, ttl}
"""


class MemoryRateLimiter:
    """Однопроцессный limiter только для локальной разработки и тестов."""

    def __init__(
        self,
        limit: int,
        window_seconds: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limit = limit
        self._window = window_seconds
        self._clock = clock
        self._entries: dict[str, tuple[int, float]] = {}
        self._lock = asyncio.Lock()

    async def check(self, key: str) -> None:
        async with self._lock:
            now = self._clock()
            count, expires_at = self._entries.get(key, (0, now + self._window))
            if now >= expires_at:
                count, expires_at = 0, now + self._window
            count += 1
            self._entries[key] = (count, expires_at)
            if count > self._limit:
                raise RateLimitExceeded(max(1, math.ceil(expires_at - now)))


class RedisRateLimiter:
    def __init__(self, client: Redis, limit: int, window_seconds: int) -> None:
        self._client = client
        self._limit = limit
        self._window = window_seconds

    async def check(self, key: str) -> None:
        try:
            operation = self._client.eval(REDIS_SCRIPT, 1, f"rate:{key}", str(self._window))
            result = await cast(Awaitable[Any], operation)
            count, ttl = int(result[0]), int(result[1])
        except (RedisError, OSError, TypeError, ValueError) as exc:
            raise RateLimitUnavailable from exc
        if count > self._limit:
            raise RateLimitExceeded(max(1, ttl))
