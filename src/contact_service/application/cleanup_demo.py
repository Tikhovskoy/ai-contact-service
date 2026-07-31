"""Политика ограниченной очистки истёкших demo-обращений."""

from contact_service.domain.ports import Clock, ContactRetention


class CleanupExpiredDemoContacts:
    def __init__(self, retention: ContactRetention, clock: Clock) -> None:
        self._retention = retention
        self._clock = clock

    async def execute(self, *, limit: int) -> int:
        return await self._retention.delete_expired(self._clock.now(), limit=limit)
