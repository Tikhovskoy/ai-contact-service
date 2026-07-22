"""Отдельный процесс обработки email-outbox."""

import asyncio
import logging

import httpx

from contact_service.application.process_deliveries import ProcessDeliveryJobs
from contact_service.config import Settings
from contact_service.infrastructure.database import create_engine, create_session_factory
from contact_service.infrastructure.email import EmailRenderer, ResendEmailGateway
from contact_service.infrastructure.logging import configure_logging
from contact_service.infrastructure.repositories import (
    SQLAlchemyContactRepository,
    SQLAlchemyDeliveryOutbox,
)
from contact_service.infrastructure.system import SystemClock

LOGGER = logging.getLogger("contact_service.events")


async def run() -> None:
    settings = Settings()
    configure_logging(settings.log_file, settings.log_max_bytes, settings.log_backup_count)
    engine = create_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    async with httpx.AsyncClient(
        base_url=settings.email_base_url,
        timeout=settings.email_timeout_seconds,
        limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
    ) as client:
        processor = ProcessDeliveryJobs(
            SQLAlchemyContactRepository(session_factory),
            SQLAlchemyDeliveryOutbox(session_factory),
            ResendEmailGateway(
                client,
                EmailRenderer(),
                api_key=(
                    settings.email_api_key.get_secret_value() if settings.email_api_key else None
                ),
                enabled=settings.email_enabled,
                from_address=settings.email_from,
                owner_email=settings.owner_email,
            ),
            SystemClock(),
            max_attempts=settings.email_max_attempts,
            base_backoff_seconds=settings.email_retry_base_seconds,
            max_backoff_seconds=settings.email_retry_max_seconds,
            lease_seconds=settings.email_delivery_lease_seconds,
        )
        LOGGER.info("delivery_worker_started")
        try:
            while True:
                processed = await processor.process_due(limit=settings.worker_batch_size)
                if processed == 0:
                    await asyncio.sleep(settings.worker_poll_seconds)
        finally:
            await engine.dispose()


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        LOGGER.info("delivery_worker_stopped")


if __name__ == "__main__":
    main()
