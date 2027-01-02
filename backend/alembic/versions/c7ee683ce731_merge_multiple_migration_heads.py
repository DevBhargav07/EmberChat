"""merge multiple migration heads

Revision ID: c7ee683ce731
Revises: 56f1041edbdd, b8d2e4f6a1c3
Create Date: 2027-01-01 16:00:30.428321

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c7ee683ce731'
down_revision: Union[str, None] = ('56f1041edbdd', 'b8d2e4f6a1c3')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
