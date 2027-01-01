"""add region_requests table

Normal users ask a superuser to create a new region. The superuser approves
(which creates the region) or rejects the request.

Revision ID: d9e4f6a8b1c2
Revises: a1c3e5f7b9d2
Create Date: 2026-12-31 09:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "d9e4f6a8b1c2"
down_revision: Union[str, None] = "a1c3e5f7b9d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_INDEXES = (
    ("ix_region_requests_status", "status"),
    ("ix_region_requests_requested_by_id", "requested_by_id"),
)


def upgrade() -> None:
    # The app calls create_all() on startup, so the table can already exist.
    inspector = sa.inspect(op.get_bind())
    created = "region_requests" not in inspector.get_table_names()
    if created:
        op.create_table(
            "region_requests",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(length=100), nullable=False),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
            sa.Column("requested_by_id", sa.Integer(), nullable=False),
            sa.Column("region_id", sa.Integer(), nullable=True),
            sa.Column("reviewed_by_id", sa.Integer(), nullable=True),
            sa.Column("review_note", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["requested_by_id"], ["users.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["region_id"], ["regions.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["reviewed_by_id"], ["users.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
        )
    existing = set() if created else {i["name"] for i in inspector.get_indexes("region_requests")}
    for name, column in _INDEXES:
        if name not in existing:
            op.create_index(name, "region_requests", [column], unique=False)


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "region_requests" not in inspector.get_table_names():
        return
    existing = {i["name"] for i in inspector.get_indexes("region_requests")}
    for name, _column in reversed(_INDEXES):
        if name in existing:
            op.drop_index(name, table_name="region_requests")
    op.drop_table("region_requests")
