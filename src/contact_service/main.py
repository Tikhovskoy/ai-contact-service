"""Корень композиции ASGI-приложения."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware

from contact_service.application.process_deliveries import ProcessDeliveryJobs
from contact_service.application.submit_contact import SubmitContact
from contact_service.config import AppEnvironment, Settings
from contact_service.infrastructure.ai import OpenAICompatibleAnalyzer
from contact_service.infrastructure.database import create_engine, create_session_factory
from contact_service.infrastructure.email import EmailRenderer, ResendEmailGateway
from contact_service.infrastructure.health import HealthChecker
from contact_service.infrastructure.logging import configure_logging
from contact_service.infrastructure.metrics import Metrics
from contact_service.infrastructure.rate_limit import MemoryRateLimiter, RedisRateLimiter
from contact_service.infrastructure.repositories import (
    SQLAlchemyContactRepository,
    SQLAlchemyDeliveryOutbox,
)
from contact_service.infrastructure.system import SystemClock, UUIDGenerator
from contact_service.presentation.errors import install_exception_handlers
from contact_service.presentation.frontend import install_frontend
from contact_service.presentation.middleware import (
    BodyLimitMiddleware,
    RequestContextMiddleware,
    UnexpectedErrorMiddleware,
)
from contact_service.presentation.routes import router


def create_app(settings: Settings | None = None) -> FastAPI:
    """Собрать ASGI-приложение без побочных эффектов при импорте."""
    resolved_settings = settings or Settings()
    configure_logging(
        resolved_settings.log_file,
        resolved_settings.log_max_bytes,
        resolved_settings.log_backup_count,
    )
    engine = create_engine(resolved_settings.database_url)
    session_factory = create_session_factory(engine)
    ai_client = httpx.AsyncClient(
        base_url=resolved_settings.ai_base_url,
        timeout=resolved_settings.ai_timeout_seconds,
        limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
    )
    email_client = httpx.AsyncClient(
        base_url=resolved_settings.email_base_url,
        timeout=resolved_settings.email_timeout_seconds,
        limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
    )
    redis_client = None
    if resolved_settings.redis_url:
        from redis.asyncio import Redis

        redis_client = Redis.from_url(resolved_settings.redis_url, decode_responses=True)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await ai_client.aclose()
        await email_client.aclose()
        if redis_client is not None:
            await redis_client.aclose()
        await engine.dispose()

    app = FastAPI(
        title=resolved_settings.app_name,
        version=resolved_settings.app_version,
        debug=resolved_settings.debug,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    contact_repository = SQLAlchemyContactRepository(session_factory)
    email_gateway = ResendEmailGateway(
        email_client,
        EmailRenderer(),
        api_key=(
            resolved_settings.email_api_key.get_secret_value()
            if resolved_settings.email_api_key
            else None
        ),
        enabled=resolved_settings.email_enabled,
        from_address=resolved_settings.email_from,
        owner_email=resolved_settings.owner_email,
    )
    delivery_processor = ProcessDeliveryJobs(
        contact_repository,
        SQLAlchemyDeliveryOutbox(session_factory),
        email_gateway,
        SystemClock(),
        max_attempts=resolved_settings.email_max_attempts,
        base_backoff_seconds=resolved_settings.email_retry_base_seconds,
        max_backoff_seconds=resolved_settings.email_retry_max_seconds,
        lease_seconds=resolved_settings.email_delivery_lease_seconds,
    )
    app.state.delivery_processor = delivery_processor
    app.state.submit_contact = SubmitContact(
        contact_repository,
        OpenAICompatibleAnalyzer(
            ai_client,
            api_key=(
                resolved_settings.ai_api_key.get_secret_value()
                if resolved_settings.ai_api_key
                else None
            ),
            model=resolved_settings.ai_model,
            enabled=resolved_settings.ai_enabled,
            max_attempts=resolved_settings.ai_max_attempts,
        ),
        delivery_processor,
        SystemClock(),
        UUIDGenerator(),
    )
    app.state.rate_limiter = (
        RedisRateLimiter(
            redis_client,
            resolved_settings.rate_limit_requests,
            resolved_settings.rate_limit_window_seconds,
        )
        if redis_client is not None
        else MemoryRateLimiter(
            resolved_settings.rate_limit_requests,
            resolved_settings.rate_limit_window_seconds,
        )
    )
    app.state.health_checker = HealthChecker(
        engine,
        redis_client,
        redis_required=resolved_settings.app_environment is AppEnvironment.PRODUCTION,
    )
    app.state.metrics = Metrics()
    install_exception_handlers(app)
    install_frontend(app)
    app.include_router(router)
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=list(resolved_settings.trusted_hosts),
    )
    app.add_middleware(
        BodyLimitMiddleware,
        max_body_bytes=resolved_settings.max_request_body_bytes,
    )
    app.add_middleware(UnexpectedErrorMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(resolved_settings.cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Idempotency-Key", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Retry-After"],
    )
    app.add_middleware(RequestContextMiddleware)
    return app
