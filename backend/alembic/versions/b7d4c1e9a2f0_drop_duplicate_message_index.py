"""drop duplicate message conversation index

The model now relies on ix_messages_conv_created_id (conversation_id, sent_at,
id) and no longer needs the redundant (conversation_id, id) index that only
costs writes. This migration removes it from existing databases.

Revision ID: b7d4c1e9a2f0
Revises: 6e9e0218af3f
Create Date: 2026-12-08 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "b7d4c1e9a2f0"
down_revision: Union[str, None] = "6e9e0218af3f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # IF EXISTS keeps this safe for databases created with create_all(), where
    # the duplicate index was never added.
    op.execute("DROP INDEX IF EXISTS ix_messages_converstation_id_id")


def downgrade() -> None:
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_messages_converstation_id_id "
        "ON messages (conversation_id, id)"
    )
