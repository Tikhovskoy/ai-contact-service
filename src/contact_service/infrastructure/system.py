"""Небольшие системные адаптеры времени и непрозрачных идентификаторов."""

from datetime import UTC, datetime
from uuid import uuid4


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class UUIDGenerator:
    def new(self) -> str:
        return str(uuid4())
