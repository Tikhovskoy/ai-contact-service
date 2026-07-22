"""Создать таблицы хранения обращений."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260722_01"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "contacts",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("phone", sa.String(16), nullable=False),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("comment", sa.Text(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("request_fingerprint", sa.String(128), nullable=False),
        sa.Column("idempotency_key_hash", sa.String(128), unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_contacts_status", "contacts", ["status"])
    op.create_index("ix_contacts_created_at", "contacts", ["created_at"])
    op.create_table(
        "ai_analyses",
        sa.Column(
            "contact_id",
            sa.String(64),
            sa.ForeignKey("contacts.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("category", sa.String(32)),
        sa.Column("urgency", sa.String(32)),
        sa.Column("sentiment", sa.String(32)),
        sa.Column("summary", sa.Text()),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("reason_code", sa.String(64)),
    )
    op.create_table(
        "email_deliveries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "contact_id",
            sa.String(64),
            sa.ForeignKey("contacts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("provider_message_id", sa.String(255)),
        sa.Column("error_code", sa.String(64)),
        sa.UniqueConstraint("contact_id", "kind"),
    )


def downgrade() -> None:
    op.drop_table("email_deliveries")
    op.drop_table("ai_analyses")
    op.drop_index("ix_contacts_created_at", table_name="contacts")
    op.drop_index("ix_contacts_status", table_name="contacts")
    op.drop_table("contacts")
