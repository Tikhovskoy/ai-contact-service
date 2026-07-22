"""Добавить durable outbox для повторной email-доставки."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260722_02"
down_revision: str | None = "20260722_01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "email_delivery_outbox",
        sa.Column("id", sa.String(96), primary_key=True),
        sa.Column(
            "contact_id",
            sa.String(64),
            sa.ForeignKey("contacts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("locked_until", sa.DateTime(timezone=True)),
        sa.Column("error_code", sa.String(64)),
        sa.UniqueConstraint("contact_id", "kind"),
    )
    op.create_index("ix_email_delivery_outbox_contact_id", "email_delivery_outbox", ["contact_id"])
    op.create_index("ix_email_delivery_outbox_status", "email_delivery_outbox", ["status"])
    op.create_index(
        "ix_email_delivery_outbox_next_attempt_at",
        "email_delivery_outbox",
        ["next_attempt_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_email_delivery_outbox_next_attempt_at",
        table_name="email_delivery_outbox",
    )
    op.drop_index("ix_email_delivery_outbox_status", table_name="email_delivery_outbox")
    op.drop_index("ix_email_delivery_outbox_contact_id", table_name="email_delivery_outbox")
    op.drop_table("email_delivery_outbox")
