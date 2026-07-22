"""Readiness-проверки критичных зависимостей текущего профиля запуска."""

from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine


class HealthChecker:
    def __init__(
        self, engine: AsyncEngine, redis_client: Any | None, *, redis_required: bool = False
    ) -> None:
        self._engine = engine
        self._redis = redis_client
        self._redis_required = redis_required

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
                dependencies["redis"] = "unavailable" if self._redis_required else "degraded"
                if self._redis_required:
                    return False, dependencies
        return True, dependencies
