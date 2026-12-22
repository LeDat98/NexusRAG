"""Database id for per-workspace data kept outside the database

Revision ID: c2f8a4d6e391
Revises: b8e3d1f6a527
Create Date: 2026-12-20 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c2f8a4d6e391'
down_revision: Union[str, Sequence[str], None] = 'b8e3d1f6a527'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'instance_meta',
        sa.Column('key', sa.String(50), primary_key=True),
        sa.Column('value', sa.Text(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table('instance_meta')
