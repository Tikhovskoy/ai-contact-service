from fastapi import FastAPI

from contact_service.config import AppEnvironment, Settings
from contact_service.main import create_app


def test_create_app_builds_fastapi_application() -> None:
    settings = Settings(
        app_environment=AppEnvironment.TEST,
        app_name="Test Contact Service",
        app_version="test",
    )

    app = create_app(settings)

    assert isinstance(app, FastAPI)
    assert app.title == "Test Contact Service"
    assert app.version == "test"
    assert app.state.settings is settings
