"""Потокобезопасные агрегированные счётчики без данных обращений."""

import asyncio


class Metrics:
    def __init__(self) -> None:
        self._values: dict[str, int] = {
            "contacts_total": 0,
            "ai_fallback_total": 0,
            "delivery_retry_total": 0,
        }
        self._lock = asyncio.Lock()

    async def increment(self, name: str) -> None:
        async with self._lock:
            self._values[name] = self._values.get(name, 0) + 1

    async def snapshot(self) -> dict[str, int]:
        async with self._lock:
            return dict(self._values)
