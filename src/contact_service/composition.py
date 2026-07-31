"""Выбор внешних адаптеров в единственном composition root."""

import httpx

from contact_service.config import AppEnvironment, Settings
from contact_service.domain.ports import ContactAnalyzer, EmailGateway
from contact_service.infrastructure.ai import OpenAICompatibleAnalyzer
from contact_service.infrastructure.demo import DemoContactAnalyzer, DemoEmailGateway
from contact_service.infrastructure.email import EmailRenderer, ResendEmailGateway


def build_contact_analyzer(settings: Settings, client: httpx.AsyncClient) -> ContactAnalyzer:
    if settings.app_environment is AppEnvironment.DEMO:
        return DemoContactAnalyzer(settings.demo_ai_failure)
    return OpenAICompatibleAnalyzer(
        client,
        api_key=settings.ai_api_key.get_secret_value() if settings.ai_api_key else None,
        model=settings.ai_model,
        enabled=settings.ai_enabled,
        max_attempts=settings.ai_max_attempts,
    )


def build_email_gateway(settings: Settings, client: httpx.AsyncClient) -> EmailGateway:
    if settings.app_environment is AppEnvironment.DEMO:
        return DemoEmailGateway(settings.demo_email_failure)
    return ResendEmailGateway(
        client,
        EmailRenderer(),
        api_key=settings.email_api_key.get_secret_value() if settings.email_api_key else None,
        enabled=settings.email_enabled,
        from_address=settings.email_from,
        owner_email=settings.owner_email,
    )
