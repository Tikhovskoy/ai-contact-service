from datetime import UTC, datetime

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from contact_service.application.submit_contact import SubmitContact
from contact_service.config import AppEnvironment, Settings
from contact_service.domain.models import (
    AIAnalysis,
    AnalysisStatus,
    AnalysisUnavailable,
    Contact,
    DeliveryReceipt,
    DeliveryStatus,
    EmailKind,
    PersistenceUnavailable,
)
from contact_service.infrastructure.database import create_engine, create_session_factory
from contact_service.infrastructure.orm import Base
from contact_service.infrastructure.rate_limit import MemoryRateLimiter
from contact_service.infrastructure.repositories import SQLAlchemyContactRepository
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
    async def find_by_idempotency(self, key_hash: str) -> Contact | None:
        return None

    async def create(self, contact: Contact, key_hash: str | None) -> None:
        raise PersistenceUnavailable

    async def save(self, contact: Contact) -> None:
        raise AssertionError("save must not run")


def payload() -> dict[str, str]:
    return {
        "name": "Анна Иванова",
        "phone": "+79991234567",
        "email": "anna@example.com",
        "comment": "Нужна оценка разработки API.",
    }


async def build_app(*, ai_failure: bool = False) -> tuple[FastAPI, AsyncEngine]:
    engine = create_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    app = create_app(Settings(app_environment=AppEnvironment.TEST, _env_file=None))
    app.state.submit_contact = SubmitContact(
        SQLAlchemyContactRepository(create_session_factory(engine)),
        FixedAnalyzer(ai_failure),
        SuccessfulEmail(),
        FixedClock(),
        SequentialId(),
    )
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
async def test_ai_timeout_still_returns_success() -> None:
    app, engine = await build_app(ai_failure=True)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.post("/api/contact", json=payload())
    await engine.dispose()

    assert response.status_code == 201
    assert response.json()["data"]["ai"]["status"] == "unavailable"


@pytest.mark.asyncio
async def test_persistence_failure_returns_controlled_503() -> None:
    app, engine = await build_app()
    app.state.submit_contact = SubmitContact(
        FailedRepository(), FixedAnalyzer(), SuccessfulEmail(), FixedClock(), SequentialId()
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
