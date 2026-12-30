"""add last_delivered_at to conversation_member

A message counts as delivered to a member when the member's app received it
(open WebSocket) or when the member marked it read. The timestamp lives on the
member row so it works for direct chats now and group chats later.

Revision ID: a1c3e5f7b9d2
Revises: f4c2a9b1d3e7
Create Date: 2026-12-30 09:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "a1c3e5f7b9d2"
down_revision: Union[str, None] = "f4c2a9b1d3e7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "conversation_member",
        sa.Column("last_delivered_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("conversation_member", "last_delivered_at")
