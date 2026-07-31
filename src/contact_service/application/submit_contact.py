"""Политика приложения для приёма и обработки одного обращения."""

import logging
from dataclasses import dataclass
from datetime import datetime

from contact_service.domain.models import (
    AIAnalysis,
    AnalysisStatus,
    AnalysisUnavailable,
    Contact,
    ContactStatus,
    DeliveryStatus,
    EmailKind,
    IdempotencyConflict,
    IdempotencyKeyAlreadyExists,
    PersistenceUnavailable,
)
from contact_service.domain.ports import (
    Clock,
    ContactAnalyzer,
    ContactRepository,
    DeliveryProcessor,
    IdGenerator,
)

LOGGER = logging.getLogger("contact_service.events")


@dataclass(frozen=True, slots=True)
class SubmitContactCommand:
    name: str
    phone: str
    email: str
    comment: str
    request_fingerprint: str
    idempotency_key_hash: str | None = None


@dataclass(frozen=True, slots=True)
class SubmitContactResult:
    contact_id: str
    created_at: datetime
    status: ContactStatus
    analysis_status: AnalysisStatus | None
    owner_delivery_status: DeliveryStatus | None
    user_delivery_status: DeliveryStatus | None
    analysis: AIAnalysis | None
    duplicate: bool = False


class SubmitContact:
    """Оркестрировать хранение и best-effort зависимости одного обращения."""

    def __init__(
        self,
        repository: ContactRepository,
        analyzer: ContactAnalyzer,
        delivery_processor: DeliveryProcessor,
        clock: Clock,
        id_generator: IdGenerator,
    ) -> None:
        self._repository = repository
        self._analyzer = analyzer
        self._delivery_processor = delivery_processor
        self._clock = clock
        self._id_generator = id_generator

    async def execute(self, command: SubmitContactCommand) -> SubmitContactResult:
        duplicate = await self._find_duplicate(command)
        if duplicate is not None:
            return await self._resume_duplicate(command, duplicate)

        contact = Contact(
            id=self._id_generator.new(),
            name=command.name,
            phone=command.phone,
            email=command.email,
            comment=command.comment,
            created_at=self._clock.now(),
            request_fingerprint=command.request_fingerprint,
        )
        try:
            await self._repository.create(contact, command.idempotency_key_hash)
        except IdempotencyKeyAlreadyExists:
            duplicate = await self._find_duplicate(command)
            if duplicate is None:
                raise
            return await self._resume_duplicate(command, duplicate)

        contact.start_processing()
        await self._repository.save(contact)

        analysis = await self._analyze_with_fallback(contact.comment)
        contact.attach_analysis(analysis)
        await self._repository.schedule_deliveries(
            contact,
            (EmailKind.OWNER, EmailKind.USER),
            self._clock.now(),
        )
        updated = await self._attempt_delivery(contact)
        return self._to_result(updated)

    async def _resume_duplicate(
        self, command: SubmitContactCommand, duplicate: Contact
    ) -> SubmitContactResult:
        if duplicate.status is not ContactStatus.ACCEPTED:
            if duplicate.status is ContactStatus.RECEIVED:
                duplicate.start_processing()
                await self._repository.save(duplicate)
            if duplicate.analysis is None:
                duplicate.attach_analysis(await self._analyze_with_fallback(duplicate.comment))
            await self._repository.schedule_deliveries(
                duplicate,
                (EmailKind.OWNER, EmailKind.USER),
                self._clock.now(),
            )
            duplicate = await self._attempt_delivery(duplicate)
        return self._to_result(duplicate, duplicate=True)

    async def _attempt_delivery(self, contact: Contact) -> Contact:
        try:
            await self._delivery_processor.process_due(limit=2, contact_id=contact.id)
            return await self._repository.find_by_id(contact.id) or contact
        except PersistenceUnavailable:
            LOGGER.exception(
                "delivery_processing_deferred",
                extra={
                    "contact_id": contact.id,
                    "dependency": "database",
                    "error_code": "persistence_unavailable",
                },
            )
            return contact

    async def _find_duplicate(self, command: SubmitContactCommand) -> Contact | None:
        if command.idempotency_key_hash is None:
            return None
        existing = await self._repository.find_by_idempotency(command.idempotency_key_hash)
        if existing is not None and existing.request_fingerprint != command.request_fingerprint:
            raise IdempotencyConflict
        return existing

    async def _analyze_with_fallback(self, comment: str) -> AIAnalysis:
        try:
            return await self._analyzer.analyze(comment)
        except AnalysisUnavailable as exc:
            reason_code = exc.reason_code
            LOGGER.warning(
                "ai_analysis_unavailable",
                extra={"dependency": "ai", "error_code": reason_code},
            )
        except Exception:
            reason_code = "provider_error"
            LOGGER.exception(
                "unexpected_ai_error",
                extra={"dependency": "ai", "error_code": reason_code},
            )
        return AIAnalysis(status=AnalysisStatus.UNAVAILABLE, reason_code=reason_code)

    @staticmethod
    def _to_result(contact: Contact, *, duplicate: bool = False) -> SubmitContactResult:
        owner = contact.deliveries.get(EmailKind.OWNER)
        user = contact.deliveries.get(EmailKind.USER)
        return SubmitContactResult(
            contact_id=contact.id,
            created_at=contact.created_at,
            status=contact.status,
            analysis_status=contact.analysis.status if contact.analysis else None,
            owner_delivery_status=owner.status if owner else None,
            user_delivery_status=user.status if user else None,
            analysis=contact.analysis,
            duplicate=duplicate,
        )
