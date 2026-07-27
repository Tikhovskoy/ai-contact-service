import json
from datetime import UTC, datetime

import httpx
import pytest

from contact_service.domain.models import (
    AIAnalysis,
    AnalysisStatus,
    Contact,
    ContactCategory,
    DeliveryStatus,
    EmailDeliveryError,
    Sentiment,
    Urgency,
)
from contact_service.infrastructure.email import EmailRenderer, ResendEmailGateway


def contact() -> Contact:
    return Contact(
        id="contact-1",
        name="<script>alert(1)</script>",
        phone="+79991234567",
        email="user@example.com",
        comment="<b>Untrusted HTML</b>",
        created_at=datetime(2026, 7, 22, tzinfo=UTC),
        request_fingerprint="fingerprint",
    )


def gateway(handler: httpx.MockTransport) -> ResendEmailGateway:
    return ResendEmailGateway(
        httpx.AsyncClient(transport=handler, base_url="https://email.example"),
        EmailRenderer(),
        api_key="test-key",
        enabled=True,
        from_address="Contact <sender@example.com>",
        owner_email="owner@example.com",
    )


def completed_analysis() -> AIAnalysis:
    return AIAnalysis(
        status=AnalysisStatus.COMPLETED,
        category=ContactCategory.PROJECT,
        urgency=Urgency.HIGH,
        sentiment=Sentiment.NEUTRAL,
        summary="Разработать <b>интернет-магазин</b> с онлайн-оплатой",
        tags=("интернет-магазин", "онлайн-оплата", "<срочно>"),
    )


@pytest.mark.asyncio
async def test_gateway_sends_separate_safe_owner_and_user_messages() -> None:
    payloads: list[dict[str, object]] = []
    idempotency_keys: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content))
        idempotency_keys.append(request.headers["Idempotency-Key"])
        return httpx.Response(200, json={"id": f"message-{len(payloads)}"})

    value = gateway(httpx.MockTransport(handle))
    analysis = AIAnalysis(status=AnalysisStatus.UNAVAILABLE, reason_code="disabled")
    owner = await value.send_owner(contact(), analysis)
    user = await value.send_user(contact())

    assert owner.status is DeliveryStatus.SENT
    assert user.status is DeliveryStatus.SENT
    assert payloads[0]["to"] == ["owner@example.com"]
    assert payloads[0]["reply_to"] == "user@example.com"
    assert payloads[1]["to"] == ["user@example.com"]
    assert "owner@example.com" not in json.dumps(payloads[1])
    assert "&lt;script&gt;" in str(payloads[0]["html"])
    assert "<script>" not in str(payloads[0]["html"])
    assert idempotency_keys == ["contact/contact-1/owner", "contact/contact-1/user"]


@pytest.mark.asyncio
async def test_owner_message_contains_full_localized_ai_analysis() -> None:
    payloads: list[dict[str, object]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content))
        return httpx.Response(200, json={"id": "owner-message"})

    receipt = await gateway(httpx.MockTransport(handle)).send_owner(
        contact(),
        completed_analysis(),
    )

    assert receipt.status is DeliveryStatus.SENT
    text = str(payloads[0]["text"])
    html = str(payloads[0]["html"])
    assert "Статус: Завершён" in text
    assert "Категория: Проект" in text
    assert "Срочность: Высокая" in text
    assert "Тональность: Нейтральная" in text
    assert "Что нужно сделать: Разработать <b>интернет-магазин</b>" in text
    assert "Теги: интернет-магазин, онлайн-оплата, <срочно>" in text
    assert "Разработать &lt;b&gt;интернет-магазин&lt;/b&gt;" in html
    assert "&lt;срочно&gt;" in html
    assert "<срочно>" not in html


def test_owner_message_explains_unavailable_analysis() -> None:
    rendered = EmailRenderer().owner(
        contact(),
        AIAnalysis(status=AnalysisStatus.UNAVAILABLE, reason_code="timeout"),
    )

    assert "Статус: Временно недоступен" in rendered.text
    assert "Что нужно сделать: AI-анализ не выполнен" in rendered.text
    assert "Категория: Не определена" in rendered.text


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "retryable"), [(429, True), (503, True), (400, False)])
async def test_gateway_classifies_http_failures(status: int, retryable: bool) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status)

    with pytest.raises(EmailDeliveryError) as caught:
        await gateway(httpx.MockTransport(handle)).send_user(contact())

    assert caught.value.retryable is retryable


@pytest.mark.asyncio
async def test_disabled_gateway_never_sends() -> None:
    calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"id": "message"})

    value = ResendEmailGateway(
        httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="https://email.example"),
        EmailRenderer(),
        api_key=None,
        enabled=False,
        from_address="sender@example.com",
        owner_email="owner@example.com",
    )
    with pytest.raises(EmailDeliveryError, match="disabled") as caught:
        await value.send_user(contact())
    assert calls == 0
    assert caught.value.retryable is False


@pytest.mark.asyncio
async def test_gateway_timeout_is_retryable() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("test timeout", request=request)

    with pytest.raises(EmailDeliveryError) as caught:
        await gateway(httpx.MockTransport(handle)).send_user(contact())

    assert caught.value.retryable is True
    assert caught.value.error_code == "timeout"
