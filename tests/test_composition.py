import httpx
from pydantic import SecretStr

from contact_service.composition import (
    build_contact_analyzer,
    build_email_gateway,
    build_request_delivery_processor,
)
from contact_service.config import AppEnvironment, Settings
from contact_service.infrastructure.ai import OpenAICompatibleAnalyzer
from contact_service.infrastructure.demo import (
    DeferredDemoDeliveryProcessor,
    DemoContactAnalyzer,
    DemoEmailGateway,
)
from contact_service.infrastructure.email import ResendEmailGateway


def demo_settings() -> Settings:
    return Settings(
        app_environment=AppEnvironment.DEMO,
        database_url="postgresql+asyncpg://contact:contact@postgres/contact",
        redis_url="redis://redis:6379/0",
        hmac_secret=SecretStr("demo-only-secret-with-at-least-32-characters"),
        _env_file=None,
    )


def test_demo_selects_only_network_free_adapters() -> None:
    client = httpx.AsyncClient(base_url="https://must-not-be-called.invalid")

    assert isinstance(build_contact_analyzer(demo_settings(), client), DemoContactAnalyzer)
    assert isinstance(build_email_gateway(demo_settings(), client), DemoEmailGateway)


def test_non_demo_profiles_cannot_select_demo_adapters() -> None:
    settings = Settings(app_environment=AppEnvironment.TEST, _env_file=None)
    client = httpx.AsyncClient(base_url="https://provider.example")

    assert isinstance(build_contact_analyzer(settings, client), OpenAICompatibleAnalyzer)
    assert isinstance(build_email_gateway(settings, client), ResendEmailGateway)


class DeliveryProcessorStub:
    async def process_due(self, *, limit: int, contact_id: str | None = None) -> int:
        return 0


def test_demo_defers_outbox_processing_to_worker() -> None:
    processor = DeliveryProcessorStub()

    assert isinstance(
        build_request_delivery_processor(demo_settings(), processor),
        DeferredDemoDeliveryProcessor,
    )
    assert (
        build_request_delivery_processor(
            Settings(app_environment=AppEnvironment.TEST, _env_file=None),
            processor,
        )
        is processor
    )
