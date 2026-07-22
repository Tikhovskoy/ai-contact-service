from collections.abc import AsyncGenerator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from contact_service.infrastructure.database import create_engine
from contact_service.infrastructure.health import HealthChecker


class UnavailableRedis:
    async def ping(self) -> None:
        raise OSError("redis unavailable")


@pytest.fixture
async def engine() -> AsyncGenerator[AsyncEngine]:
    value = create_engine("sqlite+aiosqlite://")
    yield value
    await value.dispose()


@pytest.mark.asyncio
async def test_required_redis_makes_instance_unready(engine: AsyncEngine) -> None:
    ready, dependencies = await HealthChecker(
        engine, UnavailableRedis(), redis_required=True
    ).check()

    assert ready is False
    assert dependencies == {"database": "ok", "redis": "unavailable"}


@pytest.mark.asyncio
async def test_optional_redis_only_degrades_readiness(engine: AsyncEngine) -> None:
    ready, dependencies = await HealthChecker(
        engine, UnavailableRedis(), redis_required=False
    ).check()

    assert ready is True
    assert dependencies == {"database": "ok", "redis": "degraded"}
