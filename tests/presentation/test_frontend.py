from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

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
    assert stylesheet.status_code == 200
    assert stylesheet.headers["content-type"].startswith("text/css")
    assert script.status_code == 200
    assert script.headers["content-type"].startswith("text/javascript")
    assert 'fetch("/api/contact"' in script.text


def test_landing_page_is_not_added_to_openapi(app_settings: Settings) -> None:
    schema = create_app(app_settings).openapi()

    assert "/" not in schema["paths"]
    assert "/assets" not in schema["paths"]
