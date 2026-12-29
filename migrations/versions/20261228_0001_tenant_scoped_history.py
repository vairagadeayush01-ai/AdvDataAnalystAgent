"""Create tenant-scoped analysis and audit storage.

Revision ID: 20261228_0001
Revises:
"""

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy import inspect

revision = "20261228_0001"
down_revision = None
branch_labels = None
depends_on = None


def _add_missing_columns(table: str, columns: list[sa.Column]) -> None:
    if context.is_offline_mode():
        for column in columns:
            op.add_column(table, column)
        return
    existing = {item["name"] for item in inspect(op.get_bind()).get_columns(table)}
    for column in columns:
        if column.name not in existing:
            op.add_column(table, column)


def _create_index_if_missing(name: str, table: str, columns: list[str]) -> None:
    existing = (
        set()
        if context.is_offline_mode()
        else {item["name"] for item in inspect(op.get_bind()).get_indexes(table)}
    )
    if name not in existing:
        op.create_index(name, table, columns)


def upgrade() -> None:
    tables = set() if context.is_offline_mode() else set(inspect(op.get_bind()).get_table_names())
    if "analyses" not in tables:
        op.create_table(
            "analyses",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("organization_id", sa.String(length=255), nullable=False, server_default="local"),
            sa.Column("user_subject", sa.String(length=255), nullable=True),
            sa.Column("question", sa.Text(), nullable=False),
            sa.Column("status", sa.String(length=32), nullable=False),
            sa.Column("sql", sa.Text(), nullable=True),
            sa.Column("result_json", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
    else:
        _add_missing_columns(
            "analyses",
            [
                sa.Column("organization_id", sa.String(255), nullable=False, server_default="local"),
                sa.Column("user_subject", sa.String(255), nullable=True),
            ],
        )
    if "audit_log" not in tables:
        op.create_table(
            "audit_log",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("organization_id", sa.String(length=255), nullable=False, server_default="local"),
            sa.Column("actor_subject", sa.String(length=255), nullable=True),
            sa.Column("action", sa.String(length=64), nullable=False),
            sa.Column("status", sa.String(length=32), nullable=False),
            sa.Column("analysis_id", sa.String(length=36), nullable=True),
            sa.Column("sql_hash", sa.String(length=64), nullable=True),
            sa.Column("row_count", sa.Integer(), nullable=True),
            sa.Column("detail", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
    else:
        _add_missing_columns(
            "audit_log",
            [
                sa.Column("organization_id", sa.String(255), nullable=False, server_default="local"),
                sa.Column("actor_subject", sa.String(255), nullable=True),
            ],
        )

    _create_index_if_missing("ix_analyses_organization_id", "analyses", ["organization_id"])
    _create_index_if_missing("ix_audit_log_organization_id", "audit_log", ["organization_id"])
    _create_index_if_missing("ix_audit_log_action", "audit_log", ["action"])
    _create_index_if_missing("ix_audit_log_analysis_id", "audit_log", ["analysis_id"])
    _create_index_if_missing("ix_audit_log_created_at", "audit_log", ["created_at"])


def downgrade() -> None:
    # This baseline can adopt pre-existing local tables; dropping it could erase user history.
    pass
