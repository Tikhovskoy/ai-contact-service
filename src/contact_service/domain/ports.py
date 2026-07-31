"""Порты внешних границ, используемые сервисами приложения."""

from datetime import datetime
from typing import Protocol

from contact_service.domain.models import (
    AIAnalysis,
    Contact,
    DeliveryJob,
    DeliveryReceipt,
    EmailKind,
)


class ContactRepository(Protocol):
    async def find_by_id(self, contact_id: str) -> Contact | None: ...

    async def find_by_idempotency(self, key_hash: str) -> Contact | None: ...

    async def create(self, contact: Contact, key_hash: str | None) -> None: ...

    async def save(self, contact: Contact) -> None: ...

    async def schedule_deliveries(
        self, contact: Contact, kinds: tuple[EmailKind, ...], now: datetime
    ) -> None: ...


class ContactRetention(Protocol):
    async def delete_expired(self, now: datetime, *, limit: int) -> int: ...


class DeliveryOutbox(Protocol):
    async def claim_due(
        self,
        now: datetime,
        *,
        limit: int,
        lease_seconds: int,
        contact_id: str | None = None,
    ) -> list[DeliveryJob]: ...

    async def save_result(self, job: DeliveryJob, receipt: DeliveryReceipt) -> bool: ...

    async def mark_terminal(self, job: DeliveryJob, error_code: str) -> bool: ...


class DeliveryProcessor(Protocol):
    async def process_due(self, *, limit: int, contact_id: str | None = None) -> int: ...


class ContactAnalyzer(Protocol):
    async def analyze(self, comment: str) -> AIAnalysis: ...


class EmailGateway(Protocol):
    async def send_owner(self, contact: Contact, analysis: AIAnalysis) -> DeliveryReceipt: ...

    async def send_user(self, contact: Contact) -> DeliveryReceipt: ...


class Clock(Protocol):
    def now(self) -> datetime: ...


class IdGenerator(Protocol):
    def new(self) -> str: ...


class RateLimiter(Protocol):
    async def check(self, key: str) -> None: ...
