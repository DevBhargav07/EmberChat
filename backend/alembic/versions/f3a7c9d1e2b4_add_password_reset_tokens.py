"""add password_reset_tokens table

Single-use tokens sent by email so a user can set a new password.

Revision ID: f3a7c9d1e2b4
Revises: d9e4f6a8b1c2
Create Date: 2026-12-31 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "f3a7c9d1e2b4"
down_revision: Union[str, None] = "d9e4f6a8b1c2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # The app calls create_all() on startup, so the table can already exist.
    inspector = sa.inspect(op.get_bind())
    created = "password_reset_tokens" not in inspector.get_table_names()
    if created:
        op.create_table(
            "password_reset_tokens",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("token_hash", sa.String(length=64), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
    existing = set() if created else {i["name"] for i in inspector.get_indexes("password_reset_tokens")}
    if "ix_password_reset_tokens_user_id" not in existing:
        op.create_index(
            "ix_password_reset_tokens_user_id",
            "password_reset_tokens",
            ["user_id"],
            unique=False,
        )
    if "ix_password_reset_tokens_token_hash" not in existing:
        op.create_index(
            "ix_password_reset_tokens_token_hash",
            "password_reset_tokens",
            ["token_hash"],
            unique=True,
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "password_reset_tokens" not in inspector.get_table_names():
        return
    existing = {i["name"] for i in inspector.get_indexes("password_reset_tokens")}
    if "ix_password_reset_tokens_token_hash" in existing:
        op.drop_index("ix_password_reset_tokens_token_hash", table_name="password_reset_tokens")
    if "ix_password_reset_tokens_user_id" in existing:
        op.drop_index("ix_password_reset_tokens_user_id", table_name="password_reset_tokens")
    op.drop_table("password_reset_tokens")
