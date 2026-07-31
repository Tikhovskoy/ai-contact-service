from datetime import UTC, datetime

import pytest

from contact_service.config import DemoFailureMode
from contact_service.domain.models import (
    AnalysisStatus,
    AnalysisUnavailable,
    Contact,
    DeliveryStatus,
    EmailDeliveryError,
    EmailKind,
)
from contact_service.infrastructure.demo import DemoContactAnalyzer, DemoEmailGateway


def contact() -> Contact:
    return Contact(
        id="demo-contact",
        name="Demo User",
        phone="+79991234567",
        email="demo@example.com",
        comment="Синтетический запрос на разработку API.",
        created_at=datetime(2026, 7, 31, tzinfo=UTC),
        request_fingerprint="fingerprint",
    )


@pytest.mark.asyncio
async def test_demo_ai_is_deterministic_and_contains_full_classification() -> None:
    analyzer = DemoContactAnalyzer()

    first = await analyzer.analyze("Нужна срочная разработка API, спасибо.")
    second = await analyzer.analyze("Нужна срочная разработка API, спасибо.")

    assert first == second
    assert first.status is AnalysisStatus.COMPLETED
    assert first.category is not None
    assert first.urgency is not None
    assert first.sentiment is not None
    assert first.summary
    assert first.tags[0] == "demo"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "reason"),
    [
        (DemoFailureMode.TEMPORARY, "demo_temporary_failure"),
        (DemoFailureMode.PERMANENT, "demo_permanent_failure"),
    ],
)
async def test_demo_ai_supports_controlled_failures(mode: DemoFailureMode, reason: str) -> None:
    with pytest.raises(AnalysisUnavailable) as caught:
        await DemoContactAnalyzer(mode).analyze("Синтетический запрос.")

    assert caught.value.reason_code == reason


@pytest.mark.asyncio
async def test_demo_email_simulates_two_independent_deliveries() -> None:
    gateway = DemoEmailGateway()
    value = contact()

    owner = await gateway.send_owner(
        value,
        await DemoContactAnalyzer().analyze(value.comment),
    )
    user = await gateway.send_user(value)

    assert owner.status is DeliveryStatus.SENT
    assert user.status is DeliveryStatus.SENT
    assert owner.provider_message_id == "demo-simulated/demo-contact/owner"
    assert user.provider_message_id == "demo-simulated/demo-contact/user"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "retryable"),
    [
        (DemoFailureMode.TEMPORARY, True),
        (DemoFailureMode.PERMANENT, False),
    ],
)
async def test_demo_email_supports_controlled_failures(
    mode: DemoFailureMode, retryable: bool
) -> None:
    gateway = DemoEmailGateway(mode, failure_kind=EmailKind.OWNER)

    with pytest.raises(EmailDeliveryError) as caught:
        await gateway.send_owner(
            contact(),
            await DemoContactAnalyzer().analyze("Синтетический запрос."),
        )
    user = await gateway.send_user(contact())

    assert caught.value.retryable is retryable
    assert user.status is DeliveryStatus.SENT
