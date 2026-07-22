"""Readiness-проверки, в которых критичной считается только база данных."""

from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine


class HealthChecker:
    def __init__(self, engine: AsyncEngine, redis_client: Any | None) -> None:
        self._engine = engine
        self._redis = redis_client

    async def check(self) -> tuple[bool, dict[str, str]]:
        dependencies = {"database": "ok", "redis": "disabled"}
        try:
            async with self._engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
        except (SQLAlchemyError, OSError):
            dependencies["database"] = "unavailable"
            return False, dependencies
        if self._redis is not None:
            try:
                await self._redis.ping()
                dependencies["redis"] = "ok"
            except Exception:
                dependencies["redis"] = "degraded"
        return True, dependencies
