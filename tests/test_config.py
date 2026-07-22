import pytest
from pydantic import SecretStr, ValidationError

from contact_service.config import AppEnvironment, Settings


def test_settings_have_safe_local_defaults() -> None:
    settings = Settings(_env_file=None)

    assert settings.app_environment is AppEnvironment.LOCAL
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


def test_production_rejects_debug_mode() -> None:
    with pytest.raises(ValidationError, match="production"):
        Settings(
            app_environment=AppEnvironment.PRODUCTION,
            debug=True,
            hmac_secret=SecretStr("not-a-real-secret"),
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
            hmac_secret=SecretStr("not-a-real-secret"),
            database_url="postgresql+asyncpg://user:pass@db/service",
            redis_url="redis://redis:6379/0",
            trust_proxy_headers=True,
            _env_file=None,
        )
