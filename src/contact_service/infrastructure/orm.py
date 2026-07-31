"""SQLAlchemy-модели, относящиеся только к хранению данных."""

from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class ContactRecord(Base):
    __tablename__ = "contacts"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    phone: Mapped[str] = mapped_column(String(16))
    email: Mapped[str] = mapped_column(String(254))
    comment: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), index=True)
    request_fingerprint: Mapped[str] = mapped_column(String(128))
    idempotency_key_hash: Mapped[str | None] = mapped_column(String(128), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    analysis: Mapped["AnalysisRecord | None"] = relationship(
        back_populates="contact", cascade="all, delete-orphan", uselist=False, lazy="raise"
    )
    deliveries: Mapped[list["DeliveryRecord"]] = relationship(
        back_populates="contact", cascade="all, delete-orphan", lazy="raise"
    )


class AnalysisRecord(Base):
    __tablename__ = "ai_analyses"
    contact_id: Mapped[str] = mapped_column(
        ForeignKey("contacts.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[str] = mapped_column(String(32))
    category: Mapped[str | None] = mapped_column(String(32))
    urgency: Mapped[str | None] = mapped_column(String(32))
    sentiment: Mapped[str | None] = mapped_column(String(32))
    summary: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    reason_code: Mapped[str | None] = mapped_column(String(64))
    contact: Mapped[ContactRecord] = relationship(back_populates="analysis")


class DeliveryRecord(Base):
    __tablename__ = "email_deliveries"
    __table_args__ = (UniqueConstraint("contact_id", "kind"),)
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contact_id: Mapped[str] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(32))
    provider_message_id: Mapped[str | None] = mapped_column(String(255))
    error_code: Mapped[str | None] = mapped_column(String(64))
    contact: Mapped[ContactRecord] = relationship(back_populates="deliveries")


class DeliveryOutboxRecord(Base):
    __tablename__ = "email_delivery_outbox"
    __table_args__ = (UniqueConstraint("contact_id", "kind"),)
    id: Mapped[str] = mapped_column(String(96), primary_key=True)
    contact_id: Mapped[str] = mapped_column(
        ForeignKey("contacts.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(32), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claim_token: Mapped[str | None] = mapped_column(String(64))
    error_code: Mapped[str | None] = mapped_column(String(64))
