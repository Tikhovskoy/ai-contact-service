"""Безопасные детерминированные адаптеры публичного demo-профиля."""

import hashlib
from dataclasses import replace
from datetime import datetime, timedelta

from contact_service.config import DemoFailureMode
from contact_service.domain.models import (
    AIAnalysis,
    AnalysisStatus,
    AnalysisUnavailable,
    Contact,
    ContactCategory,
    DeliveryReceipt,
    DeliveryStatus,
    EmailDeliveryError,
    EmailKind,
    Sentiment,
    Urgency,
)
from contact_service.domain.ports import ContactRepository


class DemoContactAnalyzer:
    """Классифицировать синтетический ввод без сети и внешних квот."""

    def __init__(self, failure_mode: DemoFailureMode = DemoFailureMode.NONE) -> None:
        self._failure_mode = failure_mode

    async def analyze(self, comment: str) -> AIAnalysis:
        if self._failure_mode is DemoFailureMode.TEMPORARY:
            raise AnalysisUnavailable("demo_temporary_failure")
        if self._failure_mode is DemoFailureMode.PERMANENT:
            raise AnalysisUnavailable("demo_permanent_failure")

        normalized = " ".join(comment.casefold().split())
        category = self._category(normalized)
        urgency = (
            Urgency.HIGH
            if any(marker in normalized for marker in ("сроч", "urgent", "сегодня"))
            else Urgency.NORMAL
        )
        sentiment = (
            Sentiment.POSITIVE
            if any(marker in normalized for marker in ("спасибо", "отлич", "интерес"))
            else Sentiment.NEUTRAL
        )
        fingerprint = hashlib.sha256(normalized.encode()).hexdigest()[:8]
        summaries = {
            ContactCategory.PROJECT: "Синтетический запрос на оценку проекта.",
            ContactCategory.JOB: "Синтетическое обращение о сотрудничестве.",
            ContactCategory.SUPPORT: "Синтетический запрос технической поддержки.",
            ContactCategory.SPAM: "Синтетическое обращение с признаками спама.",
            ContactCategory.OTHER: "Синтетическое обращение общего характера.",
        }
        return AIAnalysis(
            status=AnalysisStatus.COMPLETED,
            category=category,
            urgency=urgency,
            sentiment=sentiment,
            summary=summaries[category],
            tags=("demo", category.value, f"sample-{fingerprint}"),
        )

    @staticmethod
    def _category(comment: str) -> ContactCategory:
        rules = (
            (ContactCategory.SPAM, ("казино", "крипто", "spam")),
            (ContactCategory.JOB, ("ищу работу", "ваканс", "резюме", "job")),
            (ContactCategory.SUPPORT, ("ошиб", "не работает", "поддерж", "support")),
            (ContactCategory.PROJECT, ("проект", "разработ", "api", "сервис")),
        )
        for category, markers in rules:
            if any(marker in comment for marker in markers):
                return category
        return ContactCategory.OTHER


class DemoEmailGateway:
    """Завершать outbox-доставку без рендеринга и отправки писем."""

    def __init__(
        self,
        failure_mode: DemoFailureMode = DemoFailureMode.NONE,
        *,
        failure_kind: EmailKind | None = None,
    ) -> None:
        self._failure_mode = failure_mode
        self._failure_kind = failure_kind

    async def send_owner(self, contact: Contact, analysis: AIAnalysis) -> DeliveryReceipt:
        return self._receipt(contact, EmailKind.OWNER)

    async def send_user(self, contact: Contact) -> DeliveryReceipt:
        return self._receipt(contact, EmailKind.USER)

    def _receipt(self, contact: Contact, kind: EmailKind) -> DeliveryReceipt:
        should_fail = self._failure_kind is None or self._failure_kind is kind
        if should_fail and self._failure_mode is DemoFailureMode.TEMPORARY:
            raise EmailDeliveryError("demo_temporary_failure", retryable=True)
        if should_fail and self._failure_mode is DemoFailureMode.PERMANENT:
            raise EmailDeliveryError("demo_permanent_failure", retryable=False)
        return DeliveryReceipt(
            kind,
            DeliveryStatus.SENT,
            provider_message_id=f"demo-simulated/{contact.id}/{kind.value}",
        )


class DemoContactRepository:
    """Минимизировать PII перед передачей aggregate durable-хранилищу."""

    def __init__(self, repository: ContactRepository, *, retention_hours: int) -> None:
        self._repository = repository
        self._retention = timedelta(hours=retention_hours)

    async def find_by_id(self, contact_id: str) -> Contact | None:
        return await self._repository.find_by_id(contact_id)

    async def find_by_idempotency(self, key_hash: str) -> Contact | None:
        return await self._repository.find_by_idempotency(key_hash)

    async def create(self, contact: Contact, key_hash: str | None) -> None:
        minimized = replace(
            contact,
            name="Demo User",
            phone="+12025550123",
            email="demo@example.com",
            comment="Synthetic demo submission; raw input is not retained.",
            expires_at=contact.created_at + self._retention,
        )
        await self._repository.create(minimized, key_hash)

    async def save(self, contact: Contact) -> None:
        await self._repository.save(contact)

    async def schedule_deliveries(
        self,
        contact: Contact,
        kinds: tuple[EmailKind, ...],
        now: datetime,
    ) -> None:
        await self._repository.schedule_deliveries(contact, kinds, now)


class DeferredDemoDeliveryProcessor:
    """Оставить durable-задачи отдельному worker-процессу в demo."""

    async def process_due(self, *, limit: int, contact_id: str | None = None) -> int:
        return 0
