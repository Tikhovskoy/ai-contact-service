"""Обработка durable email-outbox без привязки к SQLAlchemy или HTTP-провайдеру."""

import logging
from datetime import timedelta

from contact_service.domain.models import (
    Contact,
    DeliveryJob,
    DeliveryReceipt,
    DeliveryStatus,
    EmailDeliveryError,
    EmailKind,
)
from contact_service.domain.ports import Clock, ContactRepository, DeliveryOutbox, EmailGateway

LOGGER = logging.getLogger("contact_service.events")


class ProcessDeliveryJobs:
    """Захватывать due-задачи и атомарно сохранять результат каждой доставки."""

    def __init__(
        self,
        contacts: ContactRepository,
        outbox: DeliveryOutbox,
        email_gateway: EmailGateway,
        clock: Clock,
        *,
        max_attempts: int,
        base_backoff_seconds: int,
        max_backoff_seconds: int,
        lease_seconds: int,
    ) -> None:
        self._contacts = contacts
        self._outbox = outbox
        self._email_gateway = email_gateway
        self._clock = clock
        self._max_attempts = max_attempts
        self._base_backoff_seconds = base_backoff_seconds
        self._max_backoff_seconds = max_backoff_seconds
        self._lease_seconds = lease_seconds

    async def process_due(self, *, limit: int, contact_id: str | None = None) -> int:
        processed = 0
        for _ in range(limit):
            jobs = await self._outbox.claim_due(
                self._clock.now(),
                limit=1,
                lease_seconds=self._lease_seconds,
                contact_id=contact_id,
            )
            if not jobs:
                break
            await self._process(jobs[0])
            processed += 1
        return processed

    async def _process(self, job: DeliveryJob) -> None:
        contact = await self._contacts.find_by_id(job.contact_id)
        if contact is None or contact.analysis is None:
            job.mark_failed("contact_unavailable")
            saved = await self._outbox.mark_terminal(job, "contact_unavailable")
            LOGGER.error(
                "delivery_job_failed",
                extra={
                    "contact_id": job.contact_id,
                    "dependency": "database",
                    "attempt": job.attempts,
                    "error_code": "contact_unavailable",
                },
            )
            if not saved:
                self._log_stale_claim(job)
            return
        try:
            receipt = await self._send(job, contact)
        except EmailDeliveryError as exc:
            await self._record_failure(job, exc.error_code, exc.retryable)
            return
        except Exception:
            LOGGER.exception(
                "unexpected_delivery_error",
                extra={
                    "contact_id": job.contact_id,
                    "dependency": "email",
                    "attempt": job.attempts,
                    "error_code": "provider_error",
                },
            )
            await self._record_failure(job, "provider_error", retryable=True)
            return

        job.mark_sent()
        saved = await self._outbox.save_result(job, receipt)
        if not saved:
            self._log_stale_claim(job)
            return
        LOGGER.info(
            "delivery_job_sent",
            extra={
                "contact_id": job.contact_id,
                "dependency": "email",
                "attempt": job.attempts,
            },
        )

    async def _send(self, job: DeliveryJob, contact: Contact) -> DeliveryReceipt:
        if job.kind is EmailKind.OWNER:
            if contact.analysis is None:  # pragma: no cover - guarded by _process
                raise RuntimeError("analysis is required")
            return await self._email_gateway.send_owner(contact, contact.analysis)
        return await self._email_gateway.send_user(contact)

    async def _record_failure(
        self,
        job: DeliveryJob,
        error_code: str,
        retryable: bool,
    ) -> None:
        if retryable and job.attempts < self._max_attempts:
            delay = min(
                self._max_backoff_seconds,
                self._base_backoff_seconds * 2 ** (job.attempts - 1),
            )
            job.schedule_retry(self._clock.now() + timedelta(seconds=delay), error_code)
            delivery_status = DeliveryStatus.RETRY_REQUIRED
            event = "delivery_retry_scheduled"
        else:
            job.mark_failed(error_code)
            delivery_status = DeliveryStatus.FAILED
            event = "delivery_job_failed"
        receipt = DeliveryReceipt(job.kind, delivery_status, error_code=error_code)
        saved = await self._outbox.save_result(job, receipt)
        if not saved:
            self._log_stale_claim(job)
            return
        LOGGER.warning(
            event,
            extra={
                "contact_id": job.contact_id,
                "dependency": "email",
                "attempt": job.attempts,
                "error_code": error_code,
            },
        )

    @staticmethod
    def _log_stale_claim(job: DeliveryJob) -> None:
        LOGGER.warning(
            "stale_delivery_claim_ignored",
            extra={
                "contact_id": job.contact_id,
                "dependency": "database",
                "attempt": job.attempts,
                "error_code": "stale_claim",
            },
        )
