"""Store auditable, expiring approvals for expensive queries.

Revision ID: 20261229_0004
Revises: 20261229_0003
"""

from alembic import op
import sqlalchemy as sa

revision = "20261229_0004"
down_revision = "20261229_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "query_approvals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(255), nullable=False),
        sa.Column("requester_subject", sa.String(255), nullable=False),
        sa.Column("approver_subject", sa.String(255), nullable=True),
        sa.Column("sql_text", sa.Text(), nullable=False),
        sa.Column("sql_hash", sa.String(64), nullable=False),
        sa.Column("estimated_cost", sa.Float(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("decision_detail", sa.Text(), nullable=True),
        sa.Column("result_json", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_query_approvals_organization_id", "query_approvals", ["organization_id"])
    op.create_index("ix_query_approvals_status", "query_approvals", ["status"])


def downgrade() -> None:
    op.drop_table("query_approvals")
