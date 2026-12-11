"""Short display names for documents

Revision ID: f3c9a2d1b6e4
Revises: e1b6c0d4a7f2
Create Date: 2026-12-11 11:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'f3c9a2d1b6e4'
down_revision: Union[str, Sequence[str], None] = 'e1b6c0d4a7f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('documents', sa.Column('display_name', sa.String(255), nullable=True))


def downgrade() -> None:
    op.drop_column('documents', 'display_name')
