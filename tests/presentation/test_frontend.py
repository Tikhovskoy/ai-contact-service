from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from contact_service.config import AppEnvironment, Settings
from contact_service.main import create_app


@pytest.fixture
def app_settings(tmp_path: Path) -> Settings:
    return Settings(
        app_environment=AppEnvironment.TEST,
        database_url="sqlite+aiosqlite://",
        log_file=tmp_path / "frontend.jsonl",
        _env_file=None,
    )


@pytest.mark.asyncio
async def test_landing_page_and_assets_are_served(app_settings: Settings) -> None:
    app = create_app(app_settings)
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        landing = await client.get("/")
        stylesheet = await client.get("/assets/styles.css")
        script = await client.get("/assets/app.js")

    assert landing.status_code == 200
    assert landing.headers["content-type"].startswith("text/html")
    assert "default-src 'self'" in landing.headers["content-security-policy"]
    assert landing.headers["x-frame-options"] == "DENY"
    assert 'id="contact-form"' in landing.text
    assert '/assets/styles.css?v=1.0.0' in landing.text
    assert '/assets/app.js?v=1.0.0' in landing.text
    assert stylesheet.status_code == 200
    assert stylesheet.headers["content-type"].startswith("text/css")
    assert script.status_code == 200
    assert script.headers["content-type"].startswith("text/javascript")
    assert 'fetch("/api/contact"' in script.text


def test_landing_page_is_not_added_to_openapi(app_settings: Settings) -> None:
    schema = create_app(app_settings).openapi()

    assert "/" not in schema["paths"]
    assert "/assets" not in schema["paths"]


@pytest.mark.asyncio
async def test_demo_landing_has_explicit_sandbox_warning_and_synthetic_values(
    tmp_path: Path,
) -> None:
    app = create_app(
        Settings(
            app_environment=AppEnvironment.DEMO,
            database_url="postgresql+asyncpg://contact:contact@postgres/contact",
            redis_url="redis://redis:6379/0",
            hmac_secret=SecretStr("demo-only-secret-with-at-least-32-characters"),
            log_file=tmp_path / "demo-frontend.jsonl",
            _env_file=None,
        )
    )

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        landing = await client.get("/")
        script = await client.get("/assets/app.js")

    assert 'data-demo-mode="true"' in landing.text
    assert "настоящие письма не отправляются" in landing.text
    assert "Не вводите реальные" in landing.text
    assert "Симулируем две доставки" in landing.text
    assert "настоящего ответа или письма не будет" in landing.text
    assert 'form.elements.email.value = "demo@example.com"' in script.text
