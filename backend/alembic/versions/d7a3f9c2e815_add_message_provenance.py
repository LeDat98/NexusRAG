"""Number provenance for assistant answers

Revision ID: d7a3f9c2e815
Revises: c4e8a1f2b9d3
Create Date: 2026-12-11 09:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd7a3f9c2e815'
down_revision: Union[str, Sequence[str], None] = 'c4e8a1f2b9d3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('chat_messages', sa.Column('provenance', sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column('chat_messages', 'provenance')
