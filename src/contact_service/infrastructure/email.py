"""Рендеринг транзакционных писем и HTTP-адаптер Resend."""

from dataclasses import dataclass
from typing import Any

import httpx
from jinja2 import DictLoader, Environment, select_autoescape

from contact_service.domain.models import (
    AIAnalysis,
    AnalysisStatus,
    Contact,
    ContactCategory,
    DeliveryReceipt,
    DeliveryStatus,
    EmailDeliveryError,
    EmailKind,
    Sentiment,
    Urgency,
)

CATEGORY_LABELS = {
    ContactCategory.PROJECT: "Проект",
    ContactCategory.JOB: "Работа или вакансия",
    ContactCategory.SUPPORT: "Поддержка",
    ContactCategory.SPAM: "Спам",
    ContactCategory.OTHER: "Другое",
}
URGENCY_LABELS = {
    Urgency.LOW: "Низкая",
    Urgency.NORMAL: "Обычная",
    Urgency.HIGH: "Высокая",
}
SENTIMENT_LABELS = {
    Sentiment.NEGATIVE: "Негативная",
    Sentiment.NEUTRAL: "Нейтральная",
    Sentiment.POSITIVE: "Позитивная",
}

TEMPLATES = {
    "owner.txt": (
        "Новое обращение {{ contact.id }}\nИмя: {{ contact.name }}\n"
        "Телефон: {{ contact.phone }}\nEmail: {{ contact.email }}\n"
        "Комментарий: {{ contact.comment }}\n\nAI-анализ\n"
        "Статус: {{ analysis.status }}\n"
        "Категория: {{ analysis.category }}\n"
        "Срочность: {{ analysis.urgency }}\n"
        "Тональность: {{ analysis.sentiment }}\n"
        "Что нужно сделать: {{ analysis.summary }}\n"
        "Теги: {{ analysis.tags }}\n"
    ),
    "owner.html": (
        "<h1>Новое обращение</h1><p>ID: {{ contact.id }}</p>"
        "<p>Имя: {{ contact.name }}</p><p>Телефон: {{ contact.phone }}</p>"
        "<p>Email: {{ contact.email }}</p><p>Комментарий: {{ contact.comment }}</p>"
        "<h2>AI-анализ</h2><dl>"
        "<dt>Статус</dt><dd>{{ analysis.status }}</dd>"
        "<dt>Категория</dt><dd>{{ analysis.category }}</dd>"
        "<dt>Срочность</dt><dd>{{ analysis.urgency }}</dd>"
        "<dt>Тональность</dt><dd>{{ analysis.sentiment }}</dd>"
        "<dt>Что нужно сделать</dt><dd>{{ analysis.summary }}</dd>"
        "<dt>Теги</dt><dd>{{ analysis.tags }}</dd>"
        "</dl>"
    ),
    "user.txt": ("Мы получили ваше обращение ({{ contact.id }}). Скоро ответим.\n"),
    "user.html": ("<p>Мы получили ваше обращение ({{ contact.id }}).</p><p>Скоро ответим.</p>"),
}


@dataclass(frozen=True, slots=True)
class RenderedEmail:
    subject: str
    text: str
    html: str


@dataclass(frozen=True, slots=True)
class AnalysisEmailView:
    status: str
    category: str
    urgency: str
    sentiment: str
    summary: str
    tags: str

    @classmethod
    def from_analysis(cls, analysis: AIAnalysis) -> "AnalysisEmailView":
        if analysis.status is AnalysisStatus.UNAVAILABLE:
            return cls(
                status="Временно недоступен",
                category="Не определена",
                urgency="Не определена",
                sentiment="Не определена",
                summary="AI-анализ не выполнен",
                tags="Нет",
            )
        category = analysis.category
        urgency = analysis.urgency
        sentiment = analysis.sentiment
        summary = analysis.summary
        if category is None or urgency is None or sentiment is None or summary is None:
            raise ValueError("завершённый AI-анализ содержит неполные данные")
        return cls(
            status="Завершён",
            category=CATEGORY_LABELS[category],
            urgency=URGENCY_LABELS[urgency],
            sentiment=SENTIMENT_LABELS[sentiment],
            summary=summary,
            tags=", ".join(analysis.tags) or "Нет",
        )


class EmailRenderer:
    def __init__(self) -> None:
        self._environment = Environment(
            loader=DictLoader(TEMPLATES),
            autoescape=select_autoescape(enabled_extensions=("html",)),
        )

    def owner(self, contact: Contact, analysis: AIAnalysis) -> RenderedEmail:
        context = {
            "contact": contact,
            "analysis": AnalysisEmailView.from_analysis(analysis),
        }
        return RenderedEmail(
            subject=f"Новое обращение [{contact.id}]",
            text=self._environment.get_template("owner.txt").render(context),
            html=self._environment.get_template("owner.html").render(context),
        )

    def user(self, contact: Contact) -> RenderedEmail:
        context = {"contact": contact}
        return RenderedEmail(
            subject="Мы получили ваше обращение",
            text=self._environment.get_template("user.txt").render(context),
            html=self._environment.get_template("user.html").render(context),
        )


class ResendEmailGateway:
    def __init__(
        self,
        client: httpx.AsyncClient,
        renderer: EmailRenderer,
        *,
        api_key: str | None,
        enabled: bool,
        from_address: str,
        owner_email: str,
    ) -> None:
        self._client = client
        self._renderer = renderer
        self._api_key = api_key
        self._enabled = enabled
        self._from_address = from_address
        self._owner_email = owner_email

    async def send_owner(self, contact: Contact, analysis: AIAnalysis) -> DeliveryReceipt:
        rendered = self._renderer.owner(contact, analysis)
        return await self._send(
            EmailKind.OWNER,
            contact,
            rendered,
            recipient=self._owner_email,
            reply_to=contact.email,
        )

    async def send_user(self, contact: Contact) -> DeliveryReceipt:
        rendered = self._renderer.user(contact)
        return await self._send(EmailKind.USER, contact, rendered, recipient=contact.email)

    async def _send(
        self,
        kind: EmailKind,
        contact: Contact,
        rendered: RenderedEmail,
        *,
        recipient: str,
        reply_to: str | None = None,
    ) -> DeliveryReceipt:
        if not self._enabled or not self._api_key:
            raise EmailDeliveryError("disabled", retryable=False)
        payload: dict[str, Any] = {
            "from": self._from_address,
            "to": [recipient],
            "subject": rendered.subject,
            "text": rendered.text,
            "html": rendered.html,
        }
        if reply_to:
            payload["reply_to"] = reply_to
        try:
            response = await self._client.post(
                "/emails",
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Idempotency-Key": f"contact/{contact.id}/{kind.value}",
                },
                json=payload,
            )
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise EmailDeliveryError("timeout", retryable=True) from exc
        if response.status_code == 429 or response.status_code >= 500:
            raise EmailDeliveryError("provider_unavailable", retryable=True)
        if not response.is_success:
            raise EmailDeliveryError("recipient_rejected", retryable=False)
        try:
            provider_message_id = str(response.json()["id"])
        except (ValueError, KeyError, TypeError) as exc:
            raise EmailDeliveryError("invalid_response", retryable=True) from exc
        return DeliveryReceipt(kind, DeliveryStatus.SENT, provider_message_id)
