"""SQLAlchemy-реализация порта репозитория обращений."""

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from contact_service.domain.models import (
    AIAnalysis,
    AnalysisStatus,
    Contact,
    ContactCategory,
    ContactStatus,
    DeliveryReceipt,
    DeliveryStatus,
    EmailKind,
    IdempotencyKeyAlreadyExists,
    PersistenceUnavailable,
    Sentiment,
    Urgency,
)
from contact_service.infrastructure.orm import AnalysisRecord, ContactRecord, DeliveryRecord


class SQLAlchemyContactRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def find_by_idempotency(self, key_hash: str) -> Contact | None:
        statement = (
            select(ContactRecord)
            .where(ContactRecord.idempotency_key_hash == key_hash)
            .options(selectinload(ContactRecord.analysis), selectinload(ContactRecord.deliveries))
        )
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
            .options(selectinload(ContactRecord.analysis), selectinload(ContactRecord.deliveries))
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
            status=ContactStatus(record.status),
            analysis=analysis,
            deliveries=deliveries,
        )
