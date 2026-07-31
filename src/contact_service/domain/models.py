"""Независимые от framework доменные сущности и объекты-значения."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


class ContactStatus(StrEnum):
    RECEIVED = "received"
    PROCESSING = "processing"
    ACCEPTED = "accepted"


class AnalysisStatus(StrEnum):
    COMPLETED = "completed"
    UNAVAILABLE = "unavailable"


class EmailKind(StrEnum):
    OWNER = "owner"
    USER = "user"


class DeliveryStatus(StrEnum):
    PENDING = "pending"
    SENT = "sent"
    RETRY_REQUIRED = "retry_required"
    FAILED = "failed"


class OutboxStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    RETRY_SCHEDULED = "retry_scheduled"
    SENT = "sent"
    FAILED = "failed"


class ContactCategory(StrEnum):
    PROJECT = "project"
    JOB = "job"
    SUPPORT = "support"
    SPAM = "spam"
    OTHER = "other"


class Urgency(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"


class Sentiment(StrEnum):
    NEGATIVE = "negative"
    NEUTRAL = "neutral"
    POSITIVE = "positive"


@dataclass(frozen=True, slots=True)
class AIAnalysis:
    status: AnalysisStatus
    category: ContactCategory | None = None
    urgency: Urgency | None = None
    sentiment: Sentiment | None = None
    summary: str | None = None
    tags: tuple[str, ...] = ()
    reason_code: str | None = None

    def __post_init__(self) -> None:
        if self.status is AnalysisStatus.COMPLETED:
            if None in (self.category, self.urgency, self.sentiment, self.summary):
                raise DomainInvariantError("завершённый анализ требует заполненных полей")
            if self.reason_code is not None:
                raise DomainInvariantError("завершённый анализ не может содержать причину ошибки")
        elif self.reason_code is None:
            raise DomainInvariantError("недоступный анализ требует код причины")
        if len(self.tags) > 5:
            raise DomainInvariantError("анализ поддерживает не более пяти тегов")


@dataclass(frozen=True, slots=True)
class DeliveryReceipt:
    kind: EmailKind
    status: DeliveryStatus
    provider_message_id: str | None = None
    error_code: str | None = None


@dataclass(slots=True)
class DeliveryJob:
    id: str
    contact_id: str
    kind: EmailKind
    status: OutboxStatus
    attempts: int
    next_attempt_at: datetime
    claim_token: str
    locked_until: datetime | None = None
    error_code: str | None = None

    def mark_sent(self) -> None:
        self.status = OutboxStatus.SENT
        self.locked_until = None
        self.error_code = None

    def schedule_retry(self, next_attempt_at: datetime, error_code: str) -> None:
        self.status = OutboxStatus.RETRY_SCHEDULED
        self.next_attempt_at = next_attempt_at
        self.locked_until = None
        self.error_code = error_code

    def mark_failed(self, error_code: str) -> None:
        self.status = OutboxStatus.FAILED
        self.locked_until = None
        self.error_code = error_code


@dataclass(slots=True)
class Contact:
    id: str
    name: str
    phone: str
    email: str
    comment: str
    created_at: datetime
    request_fingerprint: str
    expires_at: datetime | None = None
    status: ContactStatus = ContactStatus.RECEIVED
    analysis: AIAnalysis | None = None
    deliveries: dict[EmailKind, DeliveryReceipt] = field(default_factory=dict)

    def start_processing(self) -> None:
        if self.status is not ContactStatus.RECEIVED:
            raise InvalidStatusTransition("обработку можно начать только для полученного обращения")
        self.status = ContactStatus.PROCESSING

    def attach_analysis(self, analysis: AIAnalysis) -> None:
        if self.status is not ContactStatus.PROCESSING or self.analysis is not None:
            raise InvalidStatusTransition("анализ можно добавить один раз во время обработки")
        self.analysis = analysis

    def record_delivery(self, receipt: DeliveryReceipt) -> None:
        if self.status is not ContactStatus.PROCESSING:
            raise InvalidStatusTransition("доставку можно записать только во время обработки")
        self.deliveries[receipt.kind] = receipt

    def accept_if_delivered(self) -> bool:
        sent_kinds = {
            kind
            for kind, receipt in self.deliveries.items()
            if receipt.status is DeliveryStatus.SENT
        }
        if sent_kinds != {EmailKind.OWNER, EmailKind.USER}:
            return False
        self.status = ContactStatus.ACCEPTED
        return True


class DomainError(Exception):
    """Базовый класс ожидаемых доменных ошибок."""


class DomainInvariantError(DomainError):
    """Ошибка нарушения инварианта сущности или объекта-значения."""


class InvalidStatusTransition(DomainError):
    """Ошибка недопустимого перехода жизненного цикла сущности."""


class PersistenceUnavailable(DomainError):
    """Критическое хранилище не может безопасно принять обращение."""


class IdempotencyConflict(DomainError):
    """Ключ идемпотентности повторно использован для другого запроса."""


class IdempotencyKeyAlreadyExists(DomainError):
    """Параллельный запрос первым создал запись с этим ключом идемпотентности."""


class AnalysisUnavailable(DomainError):
    """Необязательный анализатор не смог предоставить доверенный результат."""

    def __init__(self, reason_code: str) -> None:
        self.reason_code = reason_code
        super().__init__(reason_code)


class EmailDeliveryError(DomainError):
    """Попытка отправки письма завершилась типизированной безопасной ошибкой."""

    def __init__(self, error_code: str, *, retryable: bool) -> None:
        self.error_code = error_code
        self.retryable = retryable
        super().__init__(error_code)


class RateLimitExceeded(DomainError):
    def __init__(self, retry_after_seconds: int) -> None:
        self.retry_after_seconds = retry_after_seconds
        super().__init__(str(retry_after_seconds))


class RateLimitUnavailable(DomainError):
    """Production-хранилище координации rate limit недоступно."""
