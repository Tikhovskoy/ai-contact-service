from datetime import UTC, datetime

import pytest

from contact_service.domain.models import (
    AIAnalysis,
    AnalysisStatus,
    Contact,
    ContactCategory,
    ContactStatus,
    DeliveryReceipt,
    DeliveryStatus,
    DomainInvariantError,
    EmailKind,
    InvalidStatusTransition,
    Sentiment,
    Urgency,
)


def make_contact() -> Contact:
    return Contact(
        id="contact-1",
        name="Test User",
        phone="+79991234567",
        email="user@example.com",
        comment="A sufficiently long comment.",
        created_at=datetime(2026, 7, 22, tzinfo=UTC),
        request_fingerprint="fingerprint",
    )


def completed_analysis() -> AIAnalysis:
    return AIAnalysis(
        status=AnalysisStatus.COMPLETED,
        category=ContactCategory.PROJECT,
        urgency=Urgency.NORMAL,
        sentiment=Sentiment.NEUTRAL,
        summary="Project request",
    )


def test_completed_analysis_requires_all_classified_fields() -> None:
    with pytest.raises(DomainInvariantError):
        AIAnalysis(status=AnalysisStatus.COMPLETED)


def test_contact_accepts_only_after_both_deliveries() -> None:
    contact = make_contact()
    contact.start_processing()
    contact.attach_analysis(completed_analysis())
    contact.record_delivery(DeliveryReceipt(EmailKind.OWNER, DeliveryStatus.SENT))

    assert contact.accept_if_delivered() is False
    assert contact.status is ContactStatus.PROCESSING

    contact.record_delivery(DeliveryReceipt(EmailKind.USER, DeliveryStatus.SENT))

    assert contact.accept_if_delivered() is True
    assert contact.status.value == ContactStatus.ACCEPTED.value


def test_analysis_cannot_be_attached_twice() -> None:
    contact = make_contact()
    contact.start_processing()
    contact.attach_analysis(completed_analysis())

    with pytest.raises(InvalidStatusTransition):
        contact.attach_analysis(completed_analysis())
