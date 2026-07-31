"""SQLAlchemy-реализация порта репозитория обращений."""

from datetime import datetime, timedelta
from typing import cast
from uuid import uuid4

from sqlalchemy import delete, or_, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload
from sqlalchemy.sql.base import ExecutableOption
from sqlalchemy.sql.elements import ColumnElement

from contact_service.domain.models import (
    AIAnalysis,
    AnalysisStatus,
    Contact,
    ContactCategory,
    ContactStatus,
    DeliveryJob,
    DeliveryReceipt,
    DeliveryStatus,
    EmailKind,
    IdempotencyKeyAlreadyExists,
    OutboxStatus,
    PersistenceUnavailable,
    Sentiment,
    Urgency,
)
from contact_service.infrastructure.orm import (
    AnalysisRecord,
    ContactRecord,
    DeliveryOutboxRecord,
    DeliveryRecord,
)


class SQLAlchemyContactRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def find_by_id(self, contact_id: str) -> Contact | None:
        return await self._find(ContactRecord.id == contact_id)

    async def find_by_idempotency(self, key_hash: str) -> Contact | None:
        return await self._find(ContactRecord.idempotency_key_hash == key_hash)

    async def _find(self, condition: ColumnElement[bool]) -> Contact | None:
        statement = select(ContactRecord).where(condition).options(*self._aggregate_options())
        try:
            async with self._session_factory() as session:
                record = await session.scalar(statement)
                return self._to_domain(record) if record else None
        except SQLAlchemyError as exc:
            raise PersistenceUnavailable from exc

    async def create(self, contact: Contact, key_hash: str | None) -> None:
        record = ContactRecord(
            id=contact.id,
            name=contact.name,
            phone=contact.phone,
            email=contact.email,
            comment=contact.comment,
            status=contact.status.value,
            request_fingerprint=contact.request_fingerprint,
            idempotency_key_hash=key_hash,
            created_at=contact.created_at,
            expires_at=contact.expires_at,
        )
        try:
            async with self._session_factory() as session, session.begin():
                session.add(record)
        except IntegrityError as exc:
            if key_hash is not None:
                raise IdempotencyKeyAlreadyExists from exc
            raise PersistenceUnavailable from exc
        except SQLAlchemyError as exc:
            raise PersistenceUnavailable from exc

    async def save(self, contact: Contact) -> None:
        statement = (
            select(ContactRecord)
            .where(ContactRecord.id == contact.id)
            .options(*self._aggregate_options())
        )
        try:
            async with self._session_factory() as session, session.begin():
                record = await session.scalar(statement)
                if record is None:
                    raise PersistenceUnavailable
                record.status = contact.status.value
                self._sync_analysis(record, contact.analysis)
                self._sync_deliveries(record, contact.deliveries)
        except PersistenceUnavailable:
            raise
        except SQLAlchemyError as exc:
            raise PersistenceUnavailable from exc

    async def schedule_deliveries(
        self, contact: Contact, kinds: tuple[EmailKind, ...], now: datetime
    ) -> None:
        statement = (
            select(ContactRecord)
            .where(ContactRecord.id == contact.id)
            .options(*self._aggregate_options())
        )
        try:
            async with self._session_factory() as session, session.begin():
                record = await session.scalar(statement)
                if record is None:
                    raise PersistenceUnavailable
                record.status = contact.status.value
                self._sync_analysis(record, contact.analysis)
                rows = [
                    {
                        "id": f"{contact.id}:{kind.value}",
                        "contact_id": contact.id,
                        "kind": kind.value,
                        "status": OutboxStatus.PENDING.value,
                        "attempts": 0,
                        "next_attempt_at": now,
                    }
                    for kind in kinds
                ]
                if rows:
                    dialect_name = session.get_bind().dialect.name
                    if dialect_name == "postgresql":
                        insert_statement = postgresql_insert(DeliveryOutboxRecord).values(rows)
                        await session.execute(
                            insert_statement.on_conflict_do_nothing(
                                index_elements=["contact_id", "kind"]
                            )
                        )
                    elif dialect_name == "sqlite":
                        sqlite_statement = sqlite_insert(DeliveryOutboxRecord).values(rows)
                        await session.execute(
                            sqlite_statement.on_conflict_do_nothing(
                                index_elements=["contact_id", "kind"]
                            )
                        )
                    else:
                        raise PersistenceUnavailable(
                            f"Unsupported database dialect: {dialect_name}"
                        )
        except PersistenceUnavailable:
            raise
        except SQLAlchemyError as exc:
            raise PersistenceUnavailable from exc

    @staticmethod
    def _aggregate_options() -> tuple[ExecutableOption, ExecutableOption]:
        return (
            selectinload(ContactRecord.analysis),
            selectinload(ContactRecord.deliveries),
        )

    @staticmethod
    def _sync_analysis(record: ContactRecord, analysis: AIAnalysis | None) -> None:
        if analysis is None:
            return
        if record.analysis is None:
            record.analysis = AnalysisRecord(contact_id=record.id)
        target = record.analysis
        target.status = analysis.status.value
        target.category = analysis.category.value if analysis.category else None
        target.urgency = analysis.urgency.value if analysis.urgency else None
        target.sentiment = analysis.sentiment.value if analysis.sentiment else None
        target.summary = analysis.summary
        target.tags = list(analysis.tags)
        target.reason_code = analysis.reason_code

    @staticmethod
    def _sync_deliveries(
        record: ContactRecord, deliveries: dict[EmailKind, DeliveryReceipt]
    ) -> None:
        existing = {EmailKind(item.kind): item for item in record.deliveries}
        for kind, receipt in deliveries.items():
            target = existing.get(kind)
            if target is None:
                target = DeliveryRecord(contact_id=record.id, kind=kind.value)
                record.deliveries.append(target)
            target.status = receipt.status.value
            target.provider_message_id = receipt.provider_message_id
            target.error_code = receipt.error_code

    @staticmethod
    def _to_domain(record: ContactRecord) -> Contact:
        analysis = None
        if record.analysis is not None:
            source = record.analysis
            analysis = AIAnalysis(
                status=AnalysisStatus(source.status),
                category=ContactCategory(source.category) if source.category else None,
                urgency=Urgency(source.urgency) if source.urgency else None,
                sentiment=Sentiment(source.sentiment) if source.sentiment else None,
                summary=source.summary,
                tags=tuple(source.tags),
                reason_code=source.reason_code,
            )
        deliveries = {
            EmailKind(item.kind): DeliveryReceipt(
                EmailKind(item.kind),
                DeliveryStatus(item.status),
                item.provider_message_id,
                item.error_code,
            )
            for item in record.deliveries
        }
        return Contact(
            id=record.id,
            name=record.name,
            phone=record.phone,
            email=record.email,
            comment=record.comment,
            created_at=record.created_at,
            request_fingerprint=record.request_fingerprint,
            expires_at=record.expires_at,
            status=ContactStatus(record.status),
            analysis=analysis,
            deliveries=deliveries,
        )

    async def delete_expired(self, now: datetime, *, limit: int) -> int:
        """Ограниченно удалить истёкшие aggregates без загрузки PII в память."""
        due_statement = (
            select(ContactRecord.id)
            .where(ContactRecord.expires_at.is_not(None), ContactRecord.expires_at <= now)
            .order_by(ContactRecord.expires_at, ContactRecord.id)
            .limit(limit)
        )
        try:
            async with self._session_factory() as session, session.begin():
                contact_ids = list((await session.scalars(due_statement)).all())
                if not contact_ids:
                    return 0
                await session.execute(
                    delete(DeliveryOutboxRecord).where(
                        DeliveryOutboxRecord.contact_id.in_(contact_ids)
                    )
                )
                await session.execute(
                    delete(DeliveryRecord).where(DeliveryRecord.contact_id.in_(contact_ids))
                )
                await session.execute(
                    delete(AnalysisRecord).where(AnalysisRecord.contact_id.in_(contact_ids))
                )
                await session.execute(
                    delete(ContactRecord).where(ContactRecord.id.in_(contact_ids))
                )
                return len(contact_ids)
        except SQLAlchemyError as exc:
            raise PersistenceUnavailable from exc


class SQLAlchemyDeliveryOutbox:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def claim_due(
        self,
        now: datetime,
        *,
        limit: int,
        lease_seconds: int,
        contact_id: str | None = None,
    ) -> list[DeliveryJob]:
        due = or_(
            DeliveryOutboxRecord.status.in_(
                (OutboxStatus.PENDING.value, OutboxStatus.RETRY_SCHEDULED.value)
            )
            & (DeliveryOutboxRecord.next_attempt_at <= now),
            (DeliveryOutboxRecord.status == OutboxStatus.PROCESSING.value)
            & (DeliveryOutboxRecord.locked_until <= now),
        )
        statement = (
            select(DeliveryOutboxRecord)
            .where(due)
            .order_by(DeliveryOutboxRecord.next_attempt_at, DeliveryOutboxRecord.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        if contact_id is not None:
            statement = statement.where(DeliveryOutboxRecord.contact_id == contact_id)
        try:
            async with self._session_factory() as session, session.begin():
                records = list((await session.scalars(statement)).all())
                jobs = []
                for record in records:
                    record.status = OutboxStatus.PROCESSING.value
                    record.attempts += 1
                    record.locked_until = now + timedelta(seconds=lease_seconds)
                    record.claim_token = uuid4().hex
                    jobs.append(self._to_job(record))
                return jobs
        except SQLAlchemyError as exc:
            raise PersistenceUnavailable from exc

    async def save_result(self, job: DeliveryJob, receipt: DeliveryReceipt) -> bool:
        try:
            async with self._session_factory() as session, session.begin():
                job_record = await self._claimed_job(session, job)
                if job_record is None:
                    return False
                contact_statement = (
                    select(ContactRecord)
                    .where(ContactRecord.id == job.contact_id)
                    .options(*SQLAlchemyContactRepository._aggregate_options())
                    .with_for_update()
                )
                contact_record = await session.scalar(contact_statement)
                if contact_record is None:
                    job_record.status = OutboxStatus.FAILED.value
                    job_record.locked_until = None
                    job_record.claim_token = None
                    job_record.error_code = "contact_unavailable"
                    return True
                self._sync_job(job_record, job)
                SQLAlchemyContactRepository._sync_deliveries(
                    contact_record, {receipt.kind: receipt}
                )
                sent_kinds = {
                    EmailKind(item.kind)
                    for item in contact_record.deliveries
                    if item.status == DeliveryStatus.SENT.value
                }
                contact_record.status = (
                    ContactStatus.ACCEPTED.value
                    if sent_kinds == {EmailKind.OWNER, EmailKind.USER}
                    else ContactStatus.PROCESSING.value
                )
                return True
        except SQLAlchemyError as exc:
            raise PersistenceUnavailable from exc

    async def mark_terminal(self, job: DeliveryJob, error_code: str) -> bool:
        try:
            async with self._session_factory() as session, session.begin():
                job_record = await self._claimed_job(session, job)
                if job_record is None:
                    return False
                job_record.status = OutboxStatus.FAILED.value
                job_record.locked_until = None
                job_record.claim_token = None
                job_record.error_code = error_code
                return True
        except SQLAlchemyError as exc:
            raise PersistenceUnavailable from exc

    @staticmethod
    async def _claimed_job(session: AsyncSession, job: DeliveryJob) -> DeliveryOutboxRecord | None:
        statement = (
            select(DeliveryOutboxRecord)
            .where(
                DeliveryOutboxRecord.id == job.id,
                DeliveryOutboxRecord.status == OutboxStatus.PROCESSING.value,
                DeliveryOutboxRecord.claim_token == job.claim_token,
            )
            .with_for_update()
        )
        return cast(DeliveryOutboxRecord | None, await session.scalar(statement))

    @staticmethod
    def _sync_job(record: DeliveryOutboxRecord, job: DeliveryJob) -> None:
        record.status = job.status.value
        record.attempts = job.attempts
        record.next_attempt_at = job.next_attempt_at
        record.locked_until = job.locked_until
        record.claim_token = None
        record.error_code = job.error_code

    @staticmethod
    def _to_job(record: DeliveryOutboxRecord) -> DeliveryJob:
        return DeliveryJob(
            id=record.id,
            contact_id=record.contact_id,
            kind=EmailKind(record.kind),
            status=OutboxStatus(record.status),
            attempts=record.attempts,
            next_attempt_at=record.next_attempt_at,
            claim_token=record.claim_token or "",
            locked_until=record.locked_until,
            error_code=record.error_code,
        )
