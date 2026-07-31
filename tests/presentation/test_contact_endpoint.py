import json
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from contact_service.application.get_contact_status import GetContactStatus
from contact_service.application.process_deliveries import ProcessDeliveryJobs
from contact_service.application.submit_contact import SubmitContact
from contact_service.config import AppEnvironment, Settings
from contact_service.domain.models import (
    AIAnalysis,
    AnalysisStatus,
    AnalysisUnavailable,
    Contact,
    DeliveryReceipt,
    DeliveryStatus,
    EmailDeliveryError,
    EmailKind,
    PersistenceUnavailable,
)
from contact_service.infrastructure.database import create_engine, create_session_factory
from contact_service.infrastructure.demo import (
    DeferredDemoDeliveryProcessor,
    DemoContactAnalyzer,
    DemoContactRepository,
    DemoEmailGateway,
)
from contact_service.infrastructure.orm import Base
from contact_service.infrastructure.rate_limit import MemoryRateLimiter
from contact_service.infrastructure.repositories import (
    SQLAlchemyContactRepository,
    SQLAlchemyDeliveryOutbox,
)
from contact_service.main import create_app


class FixedAnalyzer:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    async def analyze(self, comment: str) -> AIAnalysis:
        if self.fail:
            raise AnalysisUnavailable("timeout")
        return AIAnalysis(status=AnalysisStatus.UNAVAILABLE, reason_code="test_mode")


class SuccessfulEmail:
    async def send_owner(self, contact: Contact, analysis: AIAnalysis) -> DeliveryReceipt:
        return DeliveryReceipt(EmailKind.OWNER, DeliveryStatus.SENT, "owner-id")

    async def send_user(self, contact: Contact) -> DeliveryReceipt:
        return DeliveryReceipt(EmailKind.USER, DeliveryStatus.SENT, "user-id")


class FailingOwnerEmail(SuccessfulEmail):
    def __init__(self, *, retryable: bool) -> None:
        self.retryable = retryable

    async def send_owner(self, contact: Contact, analysis: AIAnalysis) -> DeliveryReceipt:
        raise EmailDeliveryError("provider_failure", retryable=self.retryable)


class FixedClock:
    def now(self) -> datetime:
        return datetime(2026, 7, 22, tzinfo=UTC)


class SequentialId:
    def __init__(self) -> None:
        self.value = 0

    def new(self) -> str:
        self.value += 1
        return f"contact-{self.value}"


class FailedRepository:
    async def find_by_id(self, contact_id: str) -> Contact | None:
        return None

    async def find_by_idempotency(self, key_hash: str) -> Contact | None:
        return None

    async def create(self, contact: Contact, key_hash: str | None) -> None:
        raise PersistenceUnavailable

    async def save(self, contact: Contact) -> None:
        raise AssertionError("save must not run")

    async def schedule_deliveries(
        self, contact: Contact, kinds: tuple[EmailKind, ...], now: datetime
    ) -> None:
        raise AssertionError("schedule_deliveries must not run")


class NeverProcessor:
    async def process_due(self, *, limit: int, contact_id: str | None = None) -> int:
        raise AssertionError("processor must not run")


def payload() -> dict[str, str]:
    return {
        "name": "Анна Иванова",
        "phone": "+79991234567",
        "email": "anna@example.com",
        "comment": "Нужна оценка разработки API.",
    }


async def build_app(
    *, ai_failure: bool = False, email_gateway: SuccessfulEmail | None = None
) -> tuple[FastAPI, AsyncEngine]:
    engine = create_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    app = create_app(Settings(app_environment=AppEnvironment.TEST, _env_file=None))
    session_factory = create_session_factory(engine)
    repository = SQLAlchemyContactRepository(session_factory)
    clock = FixedClock()
    processor = ProcessDeliveryJobs(
        repository,
        SQLAlchemyDeliveryOutbox(session_factory),
        email_gateway or SuccessfulEmail(),
        clock,
        max_attempts=3,
        base_backoff_seconds=5,
        max_backoff_seconds=30,
        lease_seconds=30,
    )
    app.state.submit_contact = SubmitContact(
        repository,
        FixedAnalyzer(ai_failure),
        processor,
        clock,
        SequentialId(),
    )
    app.state.contact_status = GetContactStatus(repository)
    return app, engine


@pytest.mark.asyncio
async def test_contact_endpoint_runs_full_flow_and_is_idempotent() -> None:
    app, engine = await build_app()
    transport = ASGITransport(app=app)
    headers = {"Idempotency-Key": "unique-request-key-123"}
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        first = await client.post("/api/contact", json=payload(), headers=headers)
        second = await client.post("/api/contact", json=payload(), headers=headers)
    await engine.dispose()

    assert first.status_code == 201
    assert first.json()["data"]["status"] == "accepted"
    assert first.json()["data"]["delivery"]["status"] == "sent"
    assert second.status_code == 201
    assert second.json()["data"]["id"] == first.json()["data"]["id"]


@pytest.mark.asyncio
async def test_public_status_returns_processing_details_without_pii() -> None:
    app, engine = await build_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        submitted = await client.post("/api/contact", json=payload())
        status = await client.get(f"/api/contact/{submitted.json()['data']['id']}/status")
        missing = await client.get("/api/contact/missing-contact/status")
    await engine.dispose()

    assert status.status_code == 200
    assert status.json()["data"]["delivery"]["pending_jobs"] == 0
    assert status.json()["data"]["ai"]["status"] == "unavailable"
    assert "anna@example.com" not in status.text
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_demo_status_reports_ai_and_two_simulated_worker_deliveries() -> None:
    engine = create_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    settings = Settings(
        app_environment=AppEnvironment.DEMO,
        database_url="postgresql+asyncpg://contact:contact@postgres/contact",
        redis_url="redis://redis:6379/0",
        hmac_secret=SecretStr("demo-only-secret-with-at-least-32-characters"),
        _env_file=None,
    )
    app = create_app(Settings(app_environment=AppEnvironment.TEST, _env_file=None))
    app.state.settings = settings
    session_factory = create_session_factory(engine)
    stored = SQLAlchemyContactRepository(session_factory)
    contacts = DemoContactRepository(stored, retention_hours=24)
    clock = FixedClock()
    app.state.submit_contact = SubmitContact(
        contacts,
        DemoContactAnalyzer(),
        DeferredDemoDeliveryProcessor(),
        clock,
        SequentialId(),
    )
    app.state.contact_status = GetContactStatus(contacts)
    worker = ProcessDeliveryJobs(
        stored,
        SQLAlchemyDeliveryOutbox(session_factory),
        DemoEmailGateway(),
        clock,
        max_attempts=3,
        base_backoff_seconds=5,
        max_backoff_seconds=30,
        lease_seconds=30,
    )

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        submitted = await client.post("/api/contact", json=payload())
        await worker.process_due(limit=2)
        status = await client.get(f"/api/contact/{submitted.json()['data']['id']}/status")
    persisted = await stored.find_by_id("contact-1")
    await engine.dispose()

    assert submitted.status_code == 202
    assert submitted.json()["data"]["mode"] == "demo"
    assert submitted.json()["data"]["ai"]["simulated"] is True
    assert submitted.json()["data"]["delivery"]["status"] == "queued"
    assert status.json()["data"]["status"] == "accepted"
    assert status.json()["data"]["delivery"] == {
        "status": "simulated",
        "simulated": True,
        "owner": "simulated",
        "user": "simulated",
        "pending_jobs": 0,
    }
    assert status.json()["data"]["ai"]["category"] == "project"
    assert persisted is not None
    assert persisted.email == "demo@example.com"
    assert persisted.comment == "Synthetic demo submission; raw input is not retained."


@pytest.mark.asyncio
async def test_ai_timeout_still_returns_success(capsys: pytest.CaptureFixture[str]) -> None:
    app, engine = await build_app(ai_failure=True)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.post("/api/contact", json=payload())
    await engine.dispose()

    assert response.status_code == 201
    assert response.json()["data"]["ai"]["status"] == "unavailable"
    output = capsys.readouterr().out
    assert "ai_analysis_unavailable" in output
    assert "Нужна оценка разработки API" not in output


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("retryable", "http_status", "public_status", "delivery_status"),
    [
        (True, 202, "processing", "retry_scheduled"),
        (False, 201, "partial", "failed"),
    ],
)
async def test_delivery_failure_contract_is_honest(
    retryable: bool,
    http_status: int,
    public_status: str,
    delivery_status: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    app, engine = await build_app(email_gateway=FailingOwnerEmail(retryable=retryable))
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.post("/api/contact", json=payload())
    await engine.dispose()

    assert response.status_code == http_status
    assert response.json()["data"]["status"] == public_status
    assert response.json()["data"]["delivery"]["status"] == delivery_status
    if not retryable:
        assert "повтор" not in response.json()["data"]["message"].lower()
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line]
    delivery_event = cast(
        Any,
        next(
            event
            for event in events
            if event["event"] in {"delivery_retry_scheduled", "delivery_job_failed"}
        ),
    )
    assert delivery_event["dependency"] == "email"
    assert delivery_event["error_code"] == "provider_failure"
    assert "anna@example.com" not in json.dumps(events)


@pytest.mark.asyncio
async def test_persistence_failure_returns_controlled_503() -> None:
    app, engine = await build_app()
    app.state.submit_contact = SubmitContact(
        FailedRepository(), FixedAnalyzer(), NeverProcessor(), FixedClock(), SequentialId()
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.post("/api/contact", json=payload())
    await engine.dispose()

    assert response.status_code == 503
    assert response.json()["code"] == "persistence_unavailable"
    assert "anna@example.com" not in response.text


@pytest.mark.asyncio
async def test_contact_endpoint_rejects_wrong_media_type() -> None:
    app, engine = await build_app()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.post("/api/contact", content="plain text")
    await engine.dispose()

    assert response.status_code == 415


@pytest.mark.asyncio
async def test_contact_endpoint_enforces_rate_limit_without_exposing_key() -> None:
    app, engine = await build_app()
    app.state.rate_limiter = MemoryRateLimiter(1, 60)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        accepted = await client.post("/api/contact", json=payload())
        limited = await client.post("/api/contact", json=payload())
    await engine.dispose()

    assert accepted.status_code == 201
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) > 0
    assert "anna@example.com" not in limited.text


@pytest.mark.asyncio
async def test_readiness_and_protected_metrics_expose_only_aggregates() -> None:
    app, engine = await build_app()
    app.state.settings = Settings(
        app_environment=AppEnvironment.TEST,
        metrics_enabled=True,
        metrics_token="metrics-test-token",  # noqa: S106 - non-secret test fixture
        _env_file=None,
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        ready = await client.get("/api/health/ready")
        unauthorized = await client.get("/api/metrics")
        await client.post("/api/contact", json=payload())
        metrics = await client.get(
            "/api/metrics", headers={"Authorization": "Bearer metrics-test-token"}
        )
    await engine.dispose()

    assert ready.status_code == 200
    assert ready.json()["dependencies"]["database"] == "ok"
    assert unauthorized.status_code == 401
    assert metrics.status_code == 200
    assert metrics.json()["contacts_total"] == 1
    assert "email" not in metrics.text
