"""Добавить fencing token для безопасного завершения outbox-задач."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260722_03"
down_revision: str | None = "20260722_02"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "email_delivery_outbox",
        sa.Column("claim_token", sa.String(64)),
    )


def downgrade() -> None:
    op.drop_column("email_delivery_outbox", "claim_token")
