"""Add durable async job fields to analysis records.

Revision ID: 20261228_0002
Revises: 20261228_0001
"""

import sqlalchemy as sa
from alembic import op

revision = "20261228_0002"
down_revision = "20261228_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("analyses", sa.Column("idempotency_key", sa.String(128), nullable=True))
    op.add_column("analyses", sa.Column("error_message", sa.Text(), nullable=True))
    op.create_index(
        "uq_analyses_org_idempotency_key",
        "analyses",
        ["organization_id", "idempotency_key"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_analyses_org_idempotency_key", table_name="analyses")
    op.drop_column("analyses", "error_message")
    op.drop_column("analyses", "idempotency_key")
