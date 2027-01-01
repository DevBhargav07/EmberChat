"""add users.token_version to invalidate sessions on password reset

Revision ID: b8d2e4f6a1c3
Revises: f3a7c9d1e2b4
Create Date: 2026-12-31 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "b8d2e4f6a1c3"
down_revision: Union[str, None] = "f3a7c9d1e2b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_token_version() -> bool:
    inspector = sa.inspect(op.get_bind())
    return "token_version" in {c["name"] for c in inspector.get_columns("users")}


def upgrade() -> None:
    if _has_token_version():
        return
    op.add_column(
        "users",
        sa.Column("token_version", sa.Integer(), server_default="0", nullable=False),
    )


def downgrade() -> None:
    if not _has_token_version():
        return
    op.drop_column("users", "token_version")
