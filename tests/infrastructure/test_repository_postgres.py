"""Конкурентные проверки, которым необходим настоящий PostgreSQL row locking."""

import asyncio
import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import text

from contact_service.domain.models import (
    AIAnalysis,
    AnalysisStatus,
    Contact,
    ContactStatus,
    DeliveryReceipt,
    DeliveryStatus,
    EmailKind,
)
from contact_service.infrastructure.database import create_engine, create_session_factory
from contact_service.infrastructure.repositories import (
    SQLAlchemyContactRepository,
    SQLAlchemyDeliveryOutbox,
)

POSTGRES_URL = os.environ.get("CONTACT_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(
    POSTGRES_URL is None,
    reason="CONTACT_TEST_POSTGRES_URL не задан",
)


@pytest.mark.asyncio
async def test_concurrent_scheduling_creates_each_outbox_job_once() -> None:
    assert POSTGRES_URL is not None
    engine = create_engine(POSTGRES_URL)
    session_factory = create_session_factory(engine)
    contacts = SQLAlchemyContactRepository(session_factory)
    outbox = SQLAlchemyDeliveryOutbox(session_factory)
    contact_id = f"scheduling-{uuid4().hex}"
    value = Contact(
        id=contact_id,
        name="Scheduling Test",
        phone="+79991234567",
        email="scheduling@example.com",
        comment="A sufficiently long concurrent scheduling request.",
        created_at=datetime.now(UTC),
        request_fingerprint=uuid4().hex,
    )
    try:
        await contacts.create(value, None)
        value.start_processing()
        value.attach_analysis(AIAnalysis(status=AnalysisStatus.UNAVAILABLE, reason_code="test"))
        await contacts.save(value)
        now = datetime.now(UTC)

        await asyncio.gather(
            contacts.schedule_deliveries(value, (EmailKind.OWNER, EmailKind.USER), now),
            contacts.schedule_deliveries(value, (EmailKind.OWNER, EmailKind.USER), now),
        )

        jobs = await outbox.claim_due(now, limit=10, lease_seconds=30)
        assert {job.kind for job in jobs} == {EmailKind.OWNER, EmailKind.USER}
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM contacts WHERE id = :contact_id"),
                {"contact_id": contact_id},
            )
        await engine.dispose()


@pytest.mark.asyncio
async def test_concurrent_workers_cannot_downgrade_accepted_contact() -> None:
    assert POSTGRES_URL is not None
    engine = create_engine(POSTGRES_URL)
    session_factory = create_session_factory(engine)
    contacts = SQLAlchemyContactRepository(session_factory)
    outbox = SQLAlchemyDeliveryOutbox(session_factory)
    contact_id = f"concurrency-{uuid4().hex}"
    value = Contact(
        id=contact_id,
        name="Concurrency Test",
        phone="+79991234567",
        email="concurrency@example.com",
        comment="A sufficiently long concurrency test request.",
        created_at=datetime.now(UTC),
        request_fingerprint=uuid4().hex,
    )
    try:
        await contacts.create(value, None)
        value.start_processing()
        value.attach_analysis(AIAnalysis(status=AnalysisStatus.UNAVAILABLE, reason_code="test"))
        now = datetime.now(UTC)
        await contacts.schedule_deliveries(value, (EmailKind.OWNER, EmailKind.USER), now)
        jobs = await outbox.claim_due(now, limit=2, lease_seconds=30)
        for job in jobs:
            job.mark_sent()

        results = await asyncio.gather(
            *(
                outbox.save_result(
                    job,
                    DeliveryReceipt(
                        job.kind,
                        DeliveryStatus.SENT,
                        f"provider-{job.kind.value}",
                    ),
                )
                for job in jobs
            )
        )
        restored = await contacts.find_by_id(contact_id)

        assert results == [True, True]
        assert restored is not None
        assert restored.status is ContactStatus.ACCEPTED
        assert set(restored.deliveries) == {EmailKind.OWNER, EmailKind.USER}
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM contacts WHERE id = :contact_id"),
                {"contact_id": contact_id},
            )
        await engine.dispose()
