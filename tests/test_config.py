from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from contact_service.config import AppEnvironment, DemoFailureMode, Settings


def test_settings_have_safe_local_defaults() -> None:
    settings = Settings(_env_file=None)

    assert settings.app_environment is AppEnvironment.LOCAL
    assert settings.app_version == "1.0.0"
    assert settings.debug is False


def test_settings_load_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTACT_APP_ENVIRONMENT", "test")
    monkeypatch.setenv("CONTACT_APP_NAME", "Configured Service")

    settings = Settings(_env_file=None)

    assert settings.app_environment is AppEnvironment.TEST
    assert settings.app_name == "Configured Service"


def test_production_requires_hmac_secret() -> None:
    with pytest.raises(ValidationError, match="hmac_secret"):
        Settings(app_environment=AppEnvironment.PRODUCTION, _env_file=None)


def test_production_rejects_short_hmac_secret() -> None:
    with pytest.raises(ValidationError, match="не менее 32"):
        Settings(
            app_environment=AppEnvironment.PRODUCTION,
            hmac_secret=SecretStr("short-secret"),
            _env_file=None,
        )


def test_production_rejects_debug_mode() -> None:
    with pytest.raises(ValidationError, match="production"):
        Settings(
            app_environment=AppEnvironment.PRODUCTION,
            debug=True,
            hmac_secret=SecretStr("test-secret-with-at-least-32-chars"),
            _env_file=None,
        )


def test_secret_values_are_redacted_from_repr() -> None:
    marker = "sensitive-test-marker"
    settings = Settings(
        ai_api_key=SecretStr(marker),
        email_api_key=SecretStr(marker),
        hmac_secret=SecretStr(marker),
        _env_file=None,
    )

    assert marker not in repr(settings)


def test_settings_reject_email_header_injection_and_invalid_owner() -> None:
    with pytest.raises(ValidationError, match="email-"):
        Settings(owner_email="invalid-address", _env_file=None)
    with pytest.raises(ValidationError, match="email-"):
        Settings(
            email_from="Sender <sender@example.com>\r\nBcc: victim@example.com", _env_file=None
        )


def test_production_trusted_proxy_mode_requires_explicit_proxy_ips() -> None:
    with pytest.raises(ValidationError, match="trusted_proxy_ips"):
        Settings(
            app_environment=AppEnvironment.PRODUCTION,
            hmac_secret=SecretStr("test-secret-with-at-least-32-chars"),
            database_url="postgresql+asyncpg://user:pass@db/service",
            redis_url="redis://redis:6379/0",
            trust_proxy_headers=True,
            _env_file=None,
        )


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("email_max_attempts", 0, "email_max_attempts"),
        ("email_retry_base_seconds", 0, "email_retry_base_seconds"),
        ("email_delivery_lease_seconds", 1, "email_delivery_lease_seconds"),
        ("worker_poll_seconds", 0, "worker_poll_seconds"),
        ("worker_batch_size", 101, "worker_batch_size"),
    ],
)
def test_settings_validate_worker_bounds(field: str, value: object, message: str) -> None:
    overrides: dict[str, Any] = {field: value}
    with pytest.raises(ValidationError, match=message):
        Settings(**overrides, _env_file=None)


def test_settings_reject_retry_max_below_base() -> None:
    with pytest.raises(ValidationError, match="email_retry_max_seconds"):
        Settings(
            email_retry_base_seconds=10,
            email_retry_max_seconds=5,
            _env_file=None,
        )


def test_delivery_lease_must_exceed_provider_timeout() -> None:
    with pytest.raises(ValidationError, match="email_delivery_lease_seconds"):
        Settings(
            email_timeout_seconds=10,
            email_delivery_lease_seconds=14,
            _env_file=None,
        )


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"ai_enabled": True}, "ai_api_key"),
        ({"email_enabled": True}, "email_api_key"),
    ],
)
def test_enabled_provider_requires_api_key(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        Settings(**overrides, _env_file=None)


def test_demo_requires_isolated_infrastructure_and_forbids_provider_credentials() -> None:
    settings = Settings(
        app_environment=AppEnvironment.DEMO,
        database_url="postgresql+asyncpg://contact:contact@postgres/contact",
        redis_url="redis://redis:6379/0",
        hmac_secret=SecretStr("demo-only-secret-with-at-least-32-characters"),
        _env_file=None,
    )

    assert settings.demo_ai_failure is DemoFailureMode.NONE
    with pytest.raises(ValidationError, match="ключи внешних провайдеров запрещены"):
        Settings(
            app_environment=AppEnvironment.DEMO,
            database_url="postgresql+asyncpg://contact:contact@postgres/contact",
            redis_url="redis://redis:6379/0",
            hmac_secret=SecretStr("demo-only-secret-with-at-least-32-characters"),
            ai_api_key=SecretStr("must-not-be-present"),
            _env_file=None,
        )
    with pytest.raises(ValidationError, match="реальные провайдеры должны быть отключены"):
        Settings(
            app_environment=AppEnvironment.DEMO,
            database_url="postgresql+asyncpg://contact:contact@postgres/contact",
            redis_url="redis://redis:6379/0",
            hmac_secret=SecretStr("demo-only-secret-with-at-least-32-characters"),
            email_enabled=True,
            _env_file=None,
        )


def test_production_rejects_demo_failure_controls() -> None:
    with pytest.raises(ValidationError, match="demo failure"):
        Settings(
            app_environment=AppEnvironment.PRODUCTION,
            database_url="postgresql+asyncpg://contact:contact@postgres/contact",
            redis_url="redis://redis:6379/0",
            hmac_secret=SecretStr("production-secret-with-at-least-32-characters"),
            demo_ai_failure=DemoFailureMode.TEMPORARY,
            _env_file=None,
        )
