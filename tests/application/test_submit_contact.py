from copy import deepcopy
from datetime import UTC, datetime

import pytest

from contact_service.application.submit_contact import SubmitContact, SubmitContactCommand
from contact_service.domain.models import (
    AIAnalysis,
    AnalysisStatus,
    AnalysisUnavailable,
    Contact,
    ContactCategory,
    ContactStatus,
    DeliveryReceipt,
    DeliveryStatus,
    EmailDeliveryError,
    EmailKind,
    IdempotencyConflict,
    PersistenceUnavailable,
    Sentiment,
    Urgency,
)


class FakeRepository:
    def __init__(self) -> None:
        self.contacts: dict[str, Contact] = {}
        self.by_key: dict[str, str] = {}
        self.saved_statuses: list[ContactStatus] = []
        self.fail_create = False

    async def find_by_idempotency(self, key_hash: str) -> Contact | None:
        contact_id = self.by_key.get(key_hash)
        return deepcopy(self.contacts[contact_id]) if contact_id else None

    async def create(self, contact: Contact, key_hash: str | None) -> None:
        if self.fail_create:
            raise PersistenceUnavailable
        self.contacts[contact.id] = deepcopy(contact)
        if key_hash:
            self.by_key[key_hash] = contact.id

    async def save(self, contact: Contact) -> None:
        self.contacts[contact.id] = deepcopy(contact)
        self.saved_statuses.append(contact.status)


class FakeAnalyzer:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    async def analyze(self, comment: str) -> AIAnalysis:
        if self.error:
            raise self.error
        return AIAnalysis(
            status=AnalysisStatus.COMPLETED,
            category=ContactCategory.PROJECT,
            urgency=Urgency.NORMAL,
            sentiment=Sentiment.NEUTRAL,
            summary="Project request",
        )


class FakeEmailGateway:
    def __init__(
        self,
        owner_error: EmailDeliveryError | None = None,
        user_error: EmailDeliveryError | None = None,
    ) -> None:
        self.owner_error = owner_error
        self.user_error = user_error
        self.calls: list[EmailKind] = []

    async def send_owner(self, contact: Contact, analysis: AIAnalysis) -> DeliveryReceipt:
        self.calls.append(EmailKind.OWNER)
        if self.owner_error:
            raise self.owner_error
        return DeliveryReceipt(EmailKind.OWNER, DeliveryStatus.SENT, "owner-message")

    async def send_user(self, contact: Contact) -> DeliveryReceipt:
        self.calls.append(EmailKind.USER)
        if self.user_error:
            raise self.user_error
        return DeliveryReceipt(EmailKind.USER, DeliveryStatus.SENT, "user-message")


class FixedClock:
    def now(self) -> datetime:
        return datetime(2026, 7, 22, tzinfo=UTC)


class FixedIdGenerator:
    def new(self) -> str:
        return "contact-1"


def command(*, fingerprint: str = "fingerprint") -> SubmitContactCommand:
    return SubmitContactCommand(
        name="Test User",
        phone="+79991234567",
        email="user@example.com",
        comment="A sufficiently long project request.",
        request_fingerprint=fingerprint,
        idempotency_key_hash="key-hash",
    )


def build_use_case(
    repository: FakeRepository,
    analyzer: FakeAnalyzer | None = None,
    email: FakeEmailGateway | None = None,
) -> SubmitContact:
    return SubmitContact(
        repository,
        analyzer or FakeAnalyzer(),
        email or FakeEmailGateway(),
        FixedClock(),
        FixedIdGenerator(),
    )


@pytest.mark.asyncio
async def test_happy_path_persists_each_observable_stage() -> None:
    repository = FakeRepository()
    email = FakeEmailGateway()

    result = await build_use_case(repository, email=email).execute(command())

    assert result.status is ContactStatus.ACCEPTED
    assert result.analysis_status is AnalysisStatus.COMPLETED
    assert result.owner_delivery_status is DeliveryStatus.SENT
    assert result.user_delivery_status is DeliveryStatus.SENT
    assert email.calls == [EmailKind.OWNER, EmailKind.USER]
    assert repository.saved_statuses[-1] is ContactStatus.ACCEPTED


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["timeout", "rate_limited", "invalid_schema"])
async def test_ai_failure_falls_back_without_rejecting_contact(reason: str) -> None:
    repository = FakeRepository()
    analyzer = FakeAnalyzer(AnalysisUnavailable(reason))

    result = await build_use_case(repository, analyzer=analyzer).execute(command())

    assert result.status is ContactStatus.ACCEPTED
    assert result.analysis_status is AnalysisStatus.UNAVAILABLE


@pytest.mark.asyncio
async def test_owner_failure_does_not_prevent_user_attempt() -> None:
    repository = FakeRepository()
    email = FakeEmailGateway(owner_error=EmailDeliveryError("timeout", retryable=True))

    result = await build_use_case(repository, email=email).execute(command())

    assert result.status is ContactStatus.PROCESSING
    assert result.owner_delivery_status is DeliveryStatus.RETRY_REQUIRED
    assert result.user_delivery_status is DeliveryStatus.SENT
    assert email.calls == [EmailKind.OWNER, EmailKind.USER]


@pytest.mark.asyncio
async def test_user_failure_after_owner_success_is_persisted_for_retry() -> None:
    repository = FakeRepository()
    email = FakeEmailGateway(user_error=EmailDeliveryError("server_error", retryable=True))

    result = await build_use_case(repository, email=email).execute(command())

    assert result.status is ContactStatus.PROCESSING
    assert result.owner_delivery_status is DeliveryStatus.SENT
    assert result.user_delivery_status is DeliveryStatus.RETRY_REQUIRED


@pytest.mark.asyncio
async def test_persistence_failure_stops_before_external_calls() -> None:
    repository = FakeRepository()
    repository.fail_create = True
    email = FakeEmailGateway()

    with pytest.raises(PersistenceUnavailable):
        await build_use_case(repository, email=email).execute(command())

    assert email.calls == []


@pytest.mark.asyncio
async def test_idempotent_repeat_returns_existing_without_side_effects() -> None:
    repository = FakeRepository()
    email = FakeEmailGateway()
    use_case = build_use_case(repository, email=email)
    first = await use_case.execute(command())

    second = await use_case.execute(command())

    assert second.contact_id == first.contact_id
    assert second.duplicate is True
    assert email.calls == [EmailKind.OWNER, EmailKind.USER]


@pytest.mark.asyncio
async def test_idempotency_key_reuse_with_different_payload_conflicts() -> None:
    repository = FakeRepository()
    use_case = build_use_case(repository)
    await use_case.execute(command())

    with pytest.raises(IdempotencyConflict):
        await use_case.execute(command(fingerprint="different"))
