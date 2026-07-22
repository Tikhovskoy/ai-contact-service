"""Порты внешних границ, используемые сервисами приложения."""

from datetime import datetime
from typing import Protocol

from contact_service.domain.models import AIAnalysis, Contact, DeliveryReceipt


class ContactRepository(Protocol):
    async def find_by_idempotency(self, key_hash: str) -> Contact | None: ...

    async def create(self, contact: Contact, key_hash: str | None) -> None: ...

    async def save(self, contact: Contact) -> None: ...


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
