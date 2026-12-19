"""Billing kind of usage records, usage on chat messages, workspace budget action

Revision ID: a4c7e2f9d118
Revises: f5a1c3e7d204
Create Date: 2026-12-12 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a4c7e2f9d118'
down_revision: Union[str, Sequence[str], None] = 'f5a1c3e7d204'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('usage_records', sa.Column('billing', sa.String(length=10), nullable=True))
    op.add_column('chat_messages', sa.Column('usage', sa.JSON(), nullable=True))
    op.add_column('knowledge_bases', sa.Column('budget_action', sa.String(length=10), nullable=True))


def downgrade() -> None:
    op.drop_column('knowledge_bases', 'budget_action')
    op.drop_column('chat_messages', 'usage')
    op.drop_column('usage_records', 'billing')
