import asyncio
from typing import Any, cast

import pytest
from redis.asyncio import Redis
from redis.exceptions import ConnectionError

from contact_service.domain.models import RateLimitExceeded, RateLimitUnavailable
from contact_service.infrastructure.rate_limit import MemoryRateLimiter, RedisRateLimiter


@pytest.mark.asyncio
async def test_memory_limiter_is_atomic_and_returns_retry_after() -> None:
    now = 100.0
    limiter = MemoryRateLimiter(2, 60, clock=lambda: now)

    results = await asyncio.gather(
        limiter.check("hashed-key"),
        limiter.check("hashed-key"),
        limiter.check("hashed-key"),
        return_exceptions=True,
    )

    exceeded = [result for result in results if isinstance(result, RateLimitExceeded)]
    assert len(exceeded) == 1
    assert exceeded[0].retry_after_seconds == 60


@pytest.mark.asyncio
async def test_memory_limiter_resets_after_window() -> None:
    now = 100.0
    limiter = MemoryRateLimiter(1, 10, clock=lambda: now)
    await limiter.check("hashed-key")
    with pytest.raises(RateLimitExceeded):
        await limiter.check("hashed-key")

    now = 111.0
    await limiter.check("hashed-key")


@pytest.mark.asyncio
async def test_redis_failure_is_fail_closed_without_raw_identifier() -> None:
    class FailedRedis:
        async def eval(self, *args: object) -> object:
            raise ConnectionError("unavailable")

    limiter = RedisRateLimiter(cast(Redis, cast(Any, FailedRedis())), 5, 60)

    with pytest.raises(RateLimitUnavailable):
        await limiter.check("already-hmac-hashed")
