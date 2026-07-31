"""Добавить TTL для минимизированных demo-обращений."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260731_04"
down_revision: str | None = "20260722_03"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("contacts", sa.Column("expires_at", sa.DateTime(timezone=True)))
    op.create_index("ix_contacts_expires_at", "contacts", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_contacts_expires_at", table_name="contacts")
    op.drop_column("contacts", "expires_at")
