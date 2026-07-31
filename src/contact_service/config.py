"""Типизированная конфигурация, загружаемая только корнем композиции."""

from email.utils import parseaddr
from enum import StrEnum
from math import ceil
from pathlib import Path

from pydantic import EmailStr, SecretStr, TypeAdapter, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppEnvironment(StrEnum):
    """Поддерживаемые профили запуска."""

    LOCAL = "local"
    TEST = "test"
    DEMO = "demo"
    PRODUCTION = "production"


class DemoFailureMode(StrEnum):
    """Управляемые сценарии отказа безопасных demo-адаптеров."""

    NONE = "none"
    TEMPORARY = "temporary"
    PERMANENT = "permanent"


class Settings(BaseSettings):
    """Проверенная конфигурация запуска.

    Секреты представлены ``SecretStr``, поэтому ``repr`` и логи не раскрывают их случайно.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="CONTACT_",
        extra="ignore",
        frozen=True,
    )

    app_environment: AppEnvironment = AppEnvironment.LOCAL
    app_name: str = "Сервис обратной связи"
    app_version: str = "1.0.0"
    debug: bool = False
    cors_origins: tuple[str, ...] = ("http://localhost:3000",)
    trusted_hosts: tuple[str, ...] = ("localhost", "127.0.0.1", "testserver")
    max_request_body_bytes: int = 16 * 1024
    database_url: str = "sqlite+aiosqlite:///./contact_service.db"
    redis_url: str | None = None
    rate_limit_requests: int = 5
    rate_limit_window_seconds: int = 60
    trust_proxy_headers: bool = False
    trusted_proxy_ips: tuple[str, ...] = ()
    log_file: Path = Path("logs/app.jsonl")
    log_max_bytes: int = 10 * 1024 * 1024
    log_backup_count: int = 5
    metrics_enabled: bool = False
    metrics_token: SecretStr | None = None
    ai_api_key: SecretStr | None = None
    ai_base_url: str = "https://api.openai.com/v1"
    ai_model: str = "gpt-4.1-mini"
    ai_enabled: bool = False
    ai_timeout_seconds: float = 5.0
    ai_max_attempts: int = 2
    email_api_key: SecretStr | None = None
    email_enabled: bool = False
    email_base_url: str = "https://api.resend.com"
    email_from: str = "Сервис обратной связи <onboarding@resend.dev>"
    owner_email: str = "owner@example.com"
    email_timeout_seconds: float = 5.0
    email_max_attempts: int = 5
    email_retry_base_seconds: int = 5
    email_retry_max_seconds: int = 300
    email_delivery_lease_seconds: int = 30
    worker_poll_seconds: float = 1.0
    worker_batch_size: int = 20
    hmac_secret: SecretStr | None = None
    demo_ai_failure: DemoFailureMode = DemoFailureMode.NONE
    demo_email_failure: DemoFailureMode = DemoFailureMode.NONE
    demo_retention_hours: int = 24
    demo_cleanup_interval_seconds: int = 60

    @model_validator(mode="after")
    def validate_production_safety(self) -> "Settings":
        """Отклонить небезопасную или неполную production-конфигурацию."""
        if self.app_environment is AppEnvironment.PRODUCTION:
            if self.debug:
                raise ValueError("режим отладки должен быть отключён в production")
            if self.hmac_secret is None:
                raise ValueError("hmac_secret обязателен в production")
            if len(self.hmac_secret.get_secret_value()) < 32:
                raise ValueError("hmac_secret должен содержать не менее 32 символов в production")
            if "*" in self.cors_origins or "*" in self.trusted_hosts:
                raise ValueError("wildcard для origin и host запрещён в production")
            if not self.database_url.startswith("postgresql+asyncpg://"):
                raise ValueError("database_url в production должен использовать postgresql+asyncpg")
            if self.redis_url is None:
                raise ValueError("redis_url обязателен в production")
            if self.trust_proxy_headers and not self.trusted_proxy_ips:
                raise ValueError("trusted_proxy_ips обязателен при доверии proxy-заголовкам")
            if (
                self.demo_ai_failure is not DemoFailureMode.NONE
                or self.demo_email_failure is not DemoFailureMode.NONE
            ):
                raise ValueError("demo failure-сценарии запрещены в production")
        if self.app_environment is AppEnvironment.DEMO:
            if self.ai_enabled or self.email_enabled:
                raise ValueError("реальные провайдеры должны быть отключены в demo")
            if self.ai_api_key is not None or self.email_api_key is not None:
                raise ValueError("ключи внешних провайдеров запрещены в demo")
            if self.hmac_secret is None or len(self.hmac_secret.get_secret_value()) < 32:
                raise ValueError("hmac_secret должен содержать не менее 32 символов в demo")
            if not self.database_url.startswith("postgresql+asyncpg://"):
                raise ValueError("database_url в demo должен использовать postgresql+asyncpg")
            if self.redis_url is None:
                raise ValueError("redis_url обязателен в demo")
        if self.max_request_body_bytes < 1024:
            raise ValueError("max_request_body_bytes должен быть не меньше 1024")
        if not 1 <= self.ai_max_attempts <= 2:
            raise ValueError("ai_max_attempts должен быть равен одному или двум")
        if not 0.1 <= self.ai_timeout_seconds <= 10:
            raise ValueError("ai_timeout_seconds должен быть от 0.1 до 10")
        if not 0.1 <= self.email_timeout_seconds <= 10:
            raise ValueError("email_timeout_seconds должен быть от 0.1 до 10")
        if not 1 <= self.email_max_attempts <= 20:
            raise ValueError("email_max_attempts должен быть от 1 до 20")
        if self.email_retry_base_seconds < 1:
            raise ValueError("email_retry_base_seconds должен быть положительным")
        if self.email_retry_max_seconds < self.email_retry_base_seconds:
            raise ValueError("email_retry_max_seconds не может быть меньше базовой задержки")
        minimum_lease = ceil(self.email_timeout_seconds) + 5
        if self.email_delivery_lease_seconds < minimum_lease:
            raise ValueError(
                "email_delivery_lease_seconds должен превышать timeout провайдера "
                "минимум на 5 секунд"
            )
        if not 0.1 <= self.worker_poll_seconds <= 60:
            raise ValueError("worker_poll_seconds должен быть от 0.1 до 60")
        if not 1 <= self.worker_batch_size <= 100:
            raise ValueError("worker_batch_size должен быть от 1 до 100")
        if not 1 <= self.demo_retention_hours <= 168:
            raise ValueError("demo_retention_hours должен быть от 1 до 168")
        if not 10 <= self.demo_cleanup_interval_seconds <= 3600:
            raise ValueError("demo_cleanup_interval_seconds должен быть от 10 до 3600")
        if any(character in self.email_from + self.owner_email for character in ("\r", "\n")):
            raise ValueError("email-конфигурация содержит управляющие символы")
        try:
            TypeAdapter(EmailStr).validate_python(self.owner_email)
            _, from_address = parseaddr(self.email_from)
            TypeAdapter(EmailStr).validate_python(from_address)
        except ValidationError as exc:
            raise ValueError("email-конфигурация содержит некорректный адрес") from exc
        if self.rate_limit_requests < 1 or self.rate_limit_window_seconds < 1:
            raise ValueError("параметры rate limit должны быть положительными")
        if self.ai_enabled and self.ai_api_key is None:
            raise ValueError("ai_api_key обязателен при включённом AI")
        if self.email_enabled and self.email_api_key is None:
            raise ValueError("email_api_key обязателен при включённой email-доставке")
        return self
