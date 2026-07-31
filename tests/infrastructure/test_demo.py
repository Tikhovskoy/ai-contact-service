from datetime import UTC, datetime, timedelta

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
from contact_service.infrastructure.demo import (
    DemoContactAnalyzer,
    DemoContactRepository,
    DemoEmailGateway,
)


class CapturingRepository:
    def __init__(self) -> None:
        self.created: Contact | None = None

    async def find_by_id(self, contact_id: str) -> Contact | None:
        return self.created

    async def find_by_idempotency(self, key_hash: str) -> Contact | None:
        return self.created

    async def create(self, value: Contact, key_hash: str | None) -> None:
        self.created = value

    async def save(self, value: Contact) -> None:
        return None

    async def schedule_deliveries(
        self, value: Contact, kinds: tuple[EmailKind, ...], now: datetime
    ) -> None:
        return None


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


@pytest.mark.asyncio
async def test_demo_repository_does_not_persist_submitted_pii() -> None:
    stored = CapturingRepository()
    repository = DemoContactRepository(stored, retention_hours=24)
    submitted = contact()

    await repository.create(submitted, "hashed-key")

    assert stored.created is not None
    assert stored.created.name == "Demo User"
    assert stored.created.phone == "+12025550123"
    assert stored.created.email == "demo@example.com"
    assert stored.created.comment == "Synthetic demo submission; raw input is not retained."
    assert stored.created.expires_at == submitted.created_at + timedelta(hours=24)
