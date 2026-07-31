from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from contact_service.domain.models import (
    AIAnalysis,
    AnalysisStatus,
    Contact,
    ContactCategory,
    ContactStatus,
    DeliveryReceipt,
    DeliveryStatus,
    EmailKind,
    IdempotencyKeyAlreadyExists,
    OutboxStatus,
    Sentiment,
    Urgency,
)
from contact_service.infrastructure.database import create_engine, create_session_factory
from contact_service.infrastructure.orm import Base
from contact_service.infrastructure.repositories import (
    SQLAlchemyContactRepository,
    SQLAlchemyDeliveryOutbox,
)


def contact(contact_id: str = "contact-1") -> Contact:
    return Contact(
        id=contact_id,
        name="Test User",
        phone="+79991234567",
        email="user@example.com",
        comment="A sufficiently long project request.",
        created_at=datetime(2026, 7, 22, tzinfo=UTC),
        request_fingerprint="fingerprint",
    )


@pytest.fixture
async def engine() -> AsyncGenerator[AsyncEngine]:
    value = create_engine("sqlite+aiosqlite://")
    async with value.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield value
    await value.dispose()


@pytest.mark.asyncio
async def test_repository_round_trips_aggregate(engine: AsyncEngine) -> None:
    repository = SQLAlchemyContactRepository(create_session_factory(engine))
    value = contact()
    await repository.create(value, "key-hash")
    value.start_processing()
    value.attach_analysis(
        AIAnalysis(
            status=AnalysisStatus.COMPLETED,
            category=ContactCategory.PROJECT,
            urgency=Urgency.NORMAL,
            sentiment=Sentiment.NEUTRAL,
            summary="Project request",
            tags=("api",),
        )
    )
    value.record_delivery(DeliveryReceipt(EmailKind.OWNER, DeliveryStatus.SENT, "provider-message"))
    await repository.save(value)

    restored = await repository.find_by_idempotency("key-hash")

    assert restored is not None
    assert restored.analysis == value.analysis
    assert restored.deliveries == value.deliveries
    assert restored.request_fingerprint == "fingerprint"


@pytest.mark.asyncio
async def test_repository_enforces_unique_idempotency_key(engine: AsyncEngine) -> None:
    repository = SQLAlchemyContactRepository(create_session_factory(engine))
    await repository.create(contact("contact-1"), "same-key")

    with pytest.raises(IdempotencyKeyAlreadyExists):
        await repository.create(contact("contact-2"), "same-key")


@pytest.mark.asyncio
async def test_repository_deletes_only_expired_contacts(engine: AsyncEngine) -> None:
    repository = SQLAlchemyContactRepository(create_session_factory(engine))
    now = datetime(2026, 7, 31, tzinfo=UTC)
    expired = contact("expired")
    expired.expires_at = now - timedelta(seconds=1)
    retained = contact("retained")
    retained.expires_at = now + timedelta(hours=1)
    await repository.create(expired, None)
    await repository.create(retained, None)

    deleted = await repository.delete_expired(now, limit=10)

    assert deleted == 1
    assert await repository.find_by_id("expired") is None
    assert await repository.find_by_id("retained") is not None


@pytest.mark.asyncio
async def test_outbox_schedules_claims_and_atomically_saves_delivery(
    engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(engine)
    repository = SQLAlchemyContactRepository(session_factory)
    outbox = SQLAlchemyDeliveryOutbox(session_factory)
    value = contact()
    await repository.create(value, "key-hash")
    value.start_processing()
    value.attach_analysis(AIAnalysis(status=AnalysisStatus.UNAVAILABLE, reason_code="test"))
    now = datetime(2026, 7, 22, tzinfo=UTC)
    await repository.schedule_deliveries(value, (EmailKind.OWNER, EmailKind.USER), now)

    jobs = await outbox.claim_due(now, limit=2, lease_seconds=30)
    jobs[0].mark_sent()
    receipt = DeliveryReceipt(jobs[0].kind, DeliveryStatus.SENT, "provider-message")
    saved = await outbox.save_result(jobs[0], receipt)
    restored = await repository.find_by_id(value.id)

    assert len(jobs) == 2
    assert all(job.attempts == 1 for job in jobs)
    assert saved is True
    assert restored is not None
    assert restored.deliveries[jobs[0].kind].status is DeliveryStatus.SENT
    assert jobs[0].status is OutboxStatus.SENT


@pytest.mark.asyncio
async def test_outbox_scheduling_is_idempotent(engine: AsyncEngine) -> None:
    session_factory = create_session_factory(engine)
    repository = SQLAlchemyContactRepository(session_factory)
    outbox = SQLAlchemyDeliveryOutbox(session_factory)
    value = contact()
    await repository.create(value, None)
    value.start_processing()
    value.attach_analysis(AIAnalysis(status=AnalysisStatus.UNAVAILABLE, reason_code="test"))
    now = datetime(2026, 7, 22, tzinfo=UTC)

    await repository.schedule_deliveries(value, (EmailKind.OWNER, EmailKind.USER), now)
    await repository.schedule_deliveries(value, (EmailKind.OWNER, EmailKind.USER), now)

    jobs = await outbox.claim_due(now, limit=10, lease_seconds=30)
    assert {job.kind for job in jobs} == {EmailKind.OWNER, EmailKind.USER}


@pytest.mark.asyncio
async def test_outbox_does_not_claim_future_retry(engine: AsyncEngine) -> None:
    session_factory = create_session_factory(engine)
    repository = SQLAlchemyContactRepository(session_factory)
    outbox = SQLAlchemyDeliveryOutbox(session_factory)
    value = contact()
    await repository.create(value, None)
    value.start_processing()
    value.attach_analysis(AIAnalysis(status=AnalysisStatus.UNAVAILABLE, reason_code="test"))
    now = datetime(2026, 7, 22, tzinfo=UTC)
    await repository.schedule_deliveries(value, (EmailKind.OWNER,), now)
    jobs = await outbox.claim_due(now, limit=1, lease_seconds=30)
    jobs[0].schedule_retry(now.replace(hour=1), "timeout")
    await outbox.save_result(
        jobs[0],
        DeliveryReceipt(
            EmailKind.OWNER,
            DeliveryStatus.RETRY_REQUIRED,
            error_code="timeout",
        ),
    )

    assert await outbox.claim_due(now, limit=1, lease_seconds=30) == []


@pytest.mark.asyncio
async def test_outbox_recomputes_contact_status_for_independent_delivery_results(
    engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(engine)
    repository = SQLAlchemyContactRepository(session_factory)
    outbox = SQLAlchemyDeliveryOutbox(session_factory)
    value = contact()
    await repository.create(value, None)
    value.start_processing()
    value.attach_analysis(AIAnalysis(status=AnalysisStatus.UNAVAILABLE, reason_code="test"))
    now = datetime(2026, 7, 22, tzinfo=UTC)
    await repository.schedule_deliveries(value, (EmailKind.OWNER, EmailKind.USER), now)
    jobs = await outbox.claim_due(now, limit=2, lease_seconds=30)
    for job in jobs:
        job.mark_sent()

    results = []
    for job in jobs:
        results.append(
            await outbox.save_result(
                job,
                DeliveryReceipt(
                    job.kind,
                    DeliveryStatus.SENT,
                    f"provider-{job.kind.value}",
                ),
            )
        )
    restored = await repository.find_by_id(value.id)

    assert results == [True, True]
    assert restored is not None
    assert restored.status is ContactStatus.ACCEPTED
    assert set(restored.deliveries) == {EmailKind.OWNER, EmailKind.USER}


@pytest.mark.asyncio
async def test_expired_claim_cannot_overwrite_newer_delivery_result(
    engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(engine)
    repository = SQLAlchemyContactRepository(session_factory)
    outbox = SQLAlchemyDeliveryOutbox(session_factory)
    value = contact()
    await repository.create(value, None)
    value.start_processing()
    value.attach_analysis(AIAnalysis(status=AnalysisStatus.UNAVAILABLE, reason_code="test"))
    now = datetime(2026, 7, 22, tzinfo=UTC)
    await repository.schedule_deliveries(value, (EmailKind.OWNER,), now)
    old_job = (await outbox.claim_due(now, limit=1, lease_seconds=30))[0]
    new_job = (await outbox.claim_due(now + timedelta(seconds=31), limit=1, lease_seconds=30))[0]
    old_job.mark_sent()
    new_job.mark_sent()

    stale_saved = await outbox.save_result(
        old_job,
        DeliveryReceipt(EmailKind.OWNER, DeliveryStatus.SENT, "stale-provider-id"),
    )
    current_saved = await outbox.save_result(
        new_job,
        DeliveryReceipt(EmailKind.OWNER, DeliveryStatus.SENT, "current-provider-id"),
    )
    restored = await repository.find_by_id(value.id)

    assert stale_saved is False
    assert current_saved is True
    assert restored is not None
    assert restored.deliveries[EmailKind.OWNER].provider_message_id == "current-provider-id"


@pytest.mark.asyncio
async def test_terminal_outbox_state_is_saved_without_contact_aggregate(
    engine: AsyncEngine,
) -> None:
    session_factory = create_session_factory(engine)
    repository = SQLAlchemyContactRepository(session_factory)
    outbox = SQLAlchemyDeliveryOutbox(session_factory)
    value = contact()
    await repository.create(value, None)
    value.start_processing()
    value.attach_analysis(AIAnalysis(status=AnalysisStatus.UNAVAILABLE, reason_code="test"))
    now = datetime(2026, 7, 22, tzinfo=UTC)
    await repository.schedule_deliveries(value, (EmailKind.OWNER,), now)
    job = (await outbox.claim_due(now, limit=1, lease_seconds=30))[0]
    job.mark_failed("contact_unavailable")

    saved = await outbox.mark_terminal(job, "contact_unavailable")
    reclaimed = await outbox.claim_due(now + timedelta(hours=1), limit=1, lease_seconds=30)

    assert saved is True
    assert reclaimed == []
