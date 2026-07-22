"""Отдельный процесс обработки email-outbox."""

import asyncio
import logging
import signal
from types import FrameType
from typing import Protocol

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


class DeliveryProcessor(Protocol):
    async def process_due(self, *, limit: int, contact_id: str | None = None) -> int: ...


async def run_loop(
    processor: DeliveryProcessor,
    stop_event: asyncio.Event,
    *,
    batch_size: int,
    poll_seconds: float,
) -> None:
    while not stop_event.is_set():
        processed = await processor.process_due(limit=batch_size)
        if processed == 0:
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=poll_seconds)
            except TimeoutError:
                pass


async def run(
    *,
    settings: Settings | None = None,
    stop_event: asyncio.Event | None = None,
) -> None:
    settings = settings or Settings()
    stop_event = stop_event or asyncio.Event()
    configure_logging(settings.log_file, settings.log_max_bytes, settings.log_backup_count)
    engine = create_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    LOGGER.info("delivery_worker_started")
    try:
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
                        settings.email_api_key.get_secret_value()
                        if settings.email_api_key
                        else None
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
            await run_loop(
                processor,
                stop_event,
                batch_size=settings.worker_batch_size,
                poll_seconds=settings.worker_poll_seconds,
            )
    finally:
        await engine.dispose()
        LOGGER.info("delivery_worker_stopped")


def _install_signal_handlers(stop_event: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()

    def request_stop(_signum: int, _frame: FrameType | None) -> None:
        stop_event.set()

    for signal_number in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(signal_number, stop_event.set)
        except NotImplementedError:  # pragma: no cover - Windows event loop
            signal.signal(signal_number, request_stop)


async def _run_until_stopped() -> None:
    stop_event = asyncio.Event()
    _install_signal_handlers(stop_event)
    await run(stop_event=stop_event)


def main() -> None:
    try:
        asyncio.run(_run_until_stopped())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
