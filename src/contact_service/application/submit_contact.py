"""Политика приложения для приёма и обработки одного обращения."""

from dataclasses import dataclass
from datetime import datetime

from contact_service.domain.models import (
    AIAnalysis,
    AnalysisStatus,
    AnalysisUnavailable,
    Contact,
    ContactStatus,
    DeliveryReceipt,
    DeliveryStatus,
    EmailDeliveryError,
    EmailKind,
    IdempotencyConflict,
    IdempotencyKeyAlreadyExists,
)
from contact_service.domain.ports import (
    Clock,
    ContactAnalyzer,
    ContactRepository,
    EmailGateway,
    IdGenerator,
)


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
    duplicate: bool = False


class SubmitContact:
    """Оркестрировать хранение и best-effort зависимости одного обращения."""

    def __init__(
        self,
        repository: ContactRepository,
        analyzer: ContactAnalyzer,
        email_gateway: EmailGateway,
        clock: Clock,
        id_generator: IdGenerator,
    ) -> None:
        self._repository = repository
        self._analyzer = analyzer
        self._email_gateway = email_gateway
        self._clock = clock
        self._id_generator = id_generator

    async def execute(self, command: SubmitContactCommand) -> SubmitContactResult:
        duplicate = await self._find_duplicate(command)
        if duplicate is not None:
            return self._to_result(duplicate, duplicate=True)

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
            return self._to_result(duplicate, duplicate=True)

        contact.start_processing()
        await self._repository.save(contact)

        analysis = await self._analyze_with_fallback(contact.comment)
        contact.attach_analysis(analysis)
        await self._repository.save(contact)

        owner_receipt = await self._send_owner(contact, analysis)
        contact.record_delivery(owner_receipt)
        await self._repository.save(contact)

        user_receipt = await self._send_user(contact)
        contact.record_delivery(user_receipt)
        contact.accept_if_delivered()
        await self._repository.save(contact)
        return self._to_result(contact)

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
        except Exception:
            reason_code = "provider_error"
        return AIAnalysis(status=AnalysisStatus.UNAVAILABLE, reason_code=reason_code)

    async def _send_owner(self, contact: Contact, analysis: AIAnalysis) -> DeliveryReceipt:
        try:
            return await self._email_gateway.send_owner(contact, analysis)
        except EmailDeliveryError as exc:
            return self._failed_receipt(EmailKind.OWNER, exc)
        except Exception:
            return DeliveryReceipt(
                EmailKind.OWNER,
                DeliveryStatus.RETRY_REQUIRED,
                error_code="provider_error",
            )

    async def _send_user(self, contact: Contact) -> DeliveryReceipt:
        try:
            return await self._email_gateway.send_user(contact)
        except EmailDeliveryError as exc:
            return self._failed_receipt(EmailKind.USER, exc)
        except Exception:
            return DeliveryReceipt(
                EmailKind.USER,
                DeliveryStatus.RETRY_REQUIRED,
                error_code="provider_error",
            )

    @staticmethod
    def _failed_receipt(kind: EmailKind, exc: EmailDeliveryError) -> DeliveryReceipt:
        status = DeliveryStatus.RETRY_REQUIRED if exc.retryable else DeliveryStatus.FAILED
        return DeliveryReceipt(kind, status, error_code=exc.error_code)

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
            duplicate=duplicate,
        )
