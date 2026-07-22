from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest

from contact_service.application.process_deliveries import ProcessDeliveryJobs
from contact_service.application.submit_contact import SubmitContact, SubmitContactCommand
from contact_service.domain.models import (
    AIAnalysis,
    AnalysisStatus,
    AnalysisUnavailable,
    Contact,
    ContactCategory,
    ContactStatus,
    DeliveryJob,
    DeliveryReceipt,
    DeliveryStatus,
    EmailDeliveryError,
    EmailKind,
    IdempotencyConflict,
    OutboxStatus,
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
        self.jobs: dict[str, DeliveryJob] = {}
        self.claim_limits: list[int] = []

    async def find_by_id(self, contact_id: str) -> Contact | None:
        value = self.contacts.get(contact_id)
        return deepcopy(value) if value else None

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

    async def schedule_deliveries(
        self, contact: Contact, kinds: tuple[EmailKind, ...], now: datetime
    ) -> None:
        self.contacts[contact.id] = deepcopy(contact)
        self.saved_statuses.append(contact.status)
        for kind in kinds:
            job_id = f"{contact.id}:{kind.value}"
            self.jobs.setdefault(
                job_id,
                DeliveryJob(
                    id=job_id,
                    contact_id=contact.id,
                    kind=kind,
                    status=OutboxStatus.PENDING,
                    attempts=0,
                    next_attempt_at=now,
                    claim_token="",
                ),
            )

    async def claim_due(
        self,
        now: datetime,
        *,
        limit: int,
        lease_seconds: int,
        contact_id: str | None = None,
    ) -> list[DeliveryJob]:
        self.claim_limits.append(limit)
        due = [
            job
            for job in self.jobs.values()
            if (
                (
                    job.status in {OutboxStatus.PENDING, OutboxStatus.RETRY_SCHEDULED}
                    and job.next_attempt_at <= now
                )
                or (
                    job.status is OutboxStatus.PROCESSING
                    and job.locked_until is not None
                    and job.locked_until <= now
                )
            )
            and (contact_id is None or job.contact_id == contact_id)
        ][:limit]
        for job in due:
            job.status = OutboxStatus.PROCESSING
            job.attempts += 1
            job.locked_until = now + timedelta(seconds=lease_seconds)
            job.claim_token = f"claim-{job.attempts}"
        return deepcopy(due)

    async def save_result(self, job: DeliveryJob, receipt: DeliveryReceipt) -> bool:
        current = self.jobs[job.id]
        if current.status is not OutboxStatus.PROCESSING or current.claim_token != job.claim_token:
            return False
        stored_job = deepcopy(job)
        stored_job.claim_token = ""
        self.jobs[job.id] = stored_job
        contact = self.contacts[job.contact_id]
        contact.record_delivery(receipt)
        contact.accept_if_delivered()
        self.saved_statuses.append(contact.status)
        return True

    async def mark_terminal(self, job: DeliveryJob, error_code: str) -> bool:
        current = self.jobs[job.id]
        if current.status is not OutboxStatus.PROCESSING or current.claim_token != job.claim_token:
            return False
        stored_job = deepcopy(job)
        stored_job.claim_token = ""
        stored_job.error_code = error_code
        self.jobs[job.id] = stored_job
        return True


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


class UnavailableDeliveryProcessor:
    async def process_due(self, *, limit: int, contact_id: str | None = None) -> int:
        raise PersistenceUnavailable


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
    clock = FixedClock()
    gateway = email or FakeEmailGateway()
    processor = ProcessDeliveryJobs(
        repository,
        repository,
        gateway,
        clock,
        max_attempts=3,
        base_backoff_seconds=5,
        max_backoff_seconds=30,
        lease_seconds=30,
    )
    return SubmitContact(
        repository,
        analyzer or FakeAnalyzer(),
        processor,
        clock,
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
    assert repository.claim_limits == [1, 1]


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
async def test_outbox_processing_failure_does_not_reject_durable_contact() -> None:
    repository = FakeRepository()
    use_case = SubmitContact(
        repository,
        FakeAnalyzer(),
        UnavailableDeliveryProcessor(),
        FixedClock(),
        FixedIdGenerator(),
    )

    result = await use_case.execute(command())

    assert result.status is ContactStatus.PROCESSING
    assert result.owner_delivery_status is None
    assert set(repository.jobs) == {"contact-1:owner", "contact-1:user"}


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
async def test_idempotent_repeat_resumes_due_delivery() -> None:
    repository = FakeRepository()
    email = FakeEmailGateway(owner_error=EmailDeliveryError("timeout", retryable=True))
    use_case = build_use_case(repository, email=email)
    first = await use_case.execute(command())
    owner_job = repository.jobs["contact-1:owner"]
    owner_job.next_attempt_at = FixedClock().now()
    email.owner_error = None

    second = await use_case.execute(command())

    assert first.owner_delivery_status is DeliveryStatus.RETRY_REQUIRED
    assert second.status is ContactStatus.ACCEPTED
    assert second.duplicate is True
    assert email.calls == [EmailKind.OWNER, EmailKind.USER, EmailKind.OWNER]


@pytest.mark.asyncio
async def test_idempotent_repeat_resumes_pipeline_before_outbox_creation() -> None:
    repository = FakeRepository()
    interrupted = Contact(
        id="contact-interrupted",
        name="Test User",
        phone="+79991234567",
        email="user@example.com",
        comment="A sufficiently long project request.",
        created_at=FixedClock().now(),
        request_fingerprint="fingerprint",
        status=ContactStatus.PROCESSING,
    )
    repository.contacts[interrupted.id] = interrupted
    repository.by_key["key-hash"] = interrupted.id
    email = FakeEmailGateway()

    result = await build_use_case(repository, email=email).execute(command())

    assert result.status is ContactStatus.ACCEPTED
    assert result.duplicate is True
    assert email.calls == [EmailKind.OWNER, EmailKind.USER]


@pytest.mark.asyncio
async def test_permanent_delivery_failure_is_terminal() -> None:
    repository = FakeRepository()
    email = FakeEmailGateway(owner_error=EmailDeliveryError("recipient_rejected", retryable=False))

    result = await build_use_case(repository, email=email).execute(command())

    assert result.owner_delivery_status is DeliveryStatus.FAILED
    assert repository.jobs["contact-1:owner"].status is OutboxStatus.FAILED


@pytest.mark.asyncio
async def test_corrupted_outbox_job_is_persisted_as_terminal() -> None:
    repository = FakeRepository()
    broken_contact = Contact(
        id="broken-contact",
        name="Test User",
        phone="+79991234567",
        email="user@example.com",
        comment="A sufficiently long project request.",
        created_at=FixedClock().now(),
        request_fingerprint="fingerprint",
        status=ContactStatus.PROCESSING,
    )
    repository.contacts[broken_contact.id] = broken_contact
    await repository.schedule_deliveries(broken_contact, (EmailKind.OWNER,), FixedClock().now())
    processor = ProcessDeliveryJobs(
        repository,
        repository,
        FakeEmailGateway(),
        FixedClock(),
        max_attempts=3,
        base_backoff_seconds=5,
        max_backoff_seconds=30,
        lease_seconds=30,
    )

    processed = await processor.process_due(limit=1)

    assert processed == 1
    assert repository.jobs["broken-contact:owner"].status is OutboxStatus.FAILED
    assert repository.jobs["broken-contact:owner"].error_code == "contact_unavailable"


@pytest.mark.asyncio
async def test_retryable_delivery_stops_after_bounded_attempts() -> None:
    repository = FakeRepository()
    email = FakeEmailGateway(owner_error=EmailDeliveryError("timeout", retryable=True))
    use_case = build_use_case(repository, email=email)
    result = await use_case.execute(command())

    for _ in range(2):
        repository.jobs["contact-1:owner"].next_attempt_at = FixedClock().now()
        result = await use_case.execute(command())

    assert result.owner_delivery_status is DeliveryStatus.FAILED
    assert repository.jobs["contact-1:owner"].attempts == 3
    assert repository.jobs["contact-1:owner"].status is OutboxStatus.FAILED


@pytest.mark.asyncio
async def test_idempotency_key_reuse_with_different_payload_conflicts() -> None:
    repository = FakeRepository()
    use_case = build_use_case(repository)
    await use_case.execute(command())

    with pytest.raises(IdempotencyConflict):
        await use_case.execute(command(fingerprint="different"))
