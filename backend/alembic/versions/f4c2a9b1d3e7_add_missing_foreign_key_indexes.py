"""add missing foreign key indexes and drop the redundant message index

Postgres does not create an index for a foreign key by itself. These indexes
also cover queries that filter on the second column of a composite primary key
(for example conversation_member.user_id and user_regions.region_id).

Revision ID: f4c2a9b1d3e7
Revises: b7d4c1e9a2f0
Create Date: 2026-12-28 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "f4c2a9b1d3e7"
down_revision: Union[str, None] = "b7d4c1e9a2f0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_NEW_INDEXES = (
    ("ix_conversation_member_user_id", "conversation_member", "user_id"),
    ("ix_user_regions_region_id", "user_regions", "region_id"),
    ("ix_messages_sender_id", "messages", "sender_id"),
    ("ix_user_groups_group_id", "user_groups", "group_id"),
    ("ix_group_permissions_permission_id", "group_permissions", "permission_id"),
    ("ix_user_permissions_permission_id", "user_permissions", "permission_id"),
)


def upgrade() -> None:
    for name, table, column in _NEW_INDEXES:
        op.create_index(name, table, [column], unique=False)

    # Created by the first chat migration (c7878cde867d). The model dropped it
    # because ix_messages_conv_created_id starts with conversation_id, so this
    # single-column index only added write cost on migrated databases.
    # IF EXISTS keeps this safe for databases built with create_all().
    op.execute("DROP INDEX IF EXISTS ix_messages_conversation_id")


def downgrade() -> None:
    op.execute("CREATE INDEX IF NOT EXISTS ix_messages_conversation_id ON messages (conversation_id)")
    for name, table, _column in reversed(_NEW_INDEXES):
        op.drop_index(name, table_name=table)
