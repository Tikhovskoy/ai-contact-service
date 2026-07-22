from collections.abc import AsyncGenerator
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from contact_service.domain.models import (
    AIAnalysis,
    AnalysisStatus,
    Contact,
    ContactCategory,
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
    value.record_delivery(DeliveryReceipt(jobs[0].kind, DeliveryStatus.SENT, "provider-message"))
    await outbox.save_result(jobs[0], value)
    restored = await repository.find_by_id(value.id)

    assert len(jobs) == 2
    assert all(job.attempts == 1 for job in jobs)
    assert restored is not None
    assert restored.deliveries[jobs[0].kind].status is DeliveryStatus.SENT
    assert jobs[0].status is OutboxStatus.SENT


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
    value.record_delivery(
        DeliveryReceipt(EmailKind.OWNER, DeliveryStatus.RETRY_REQUIRED, error_code="timeout")
    )
    await outbox.save_result(jobs[0], value)

    assert await outbox.claim_due(now, limit=1, lease_seconds=30) == []
