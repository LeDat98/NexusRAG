"""Model and effort per chat, workspace default effort and allowed models

Revision ID: a6e3b9d1f748
Revises: c2f8a4d6e391
Create Date: 2026-12-22 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a6e3b9d1f748'
down_revision: Union[str, Sequence[str], None] = 'c2f8a4d6e391'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('chats', sa.Column('model', sa.String(100), nullable=True))
    op.add_column('chats', sa.Column('effort', sa.String(10), nullable=True))
    op.add_column('knowledge_bases', sa.Column('chat_effort', sa.String(10), nullable=True))
    op.add_column('knowledge_bases', sa.Column('allowed_models', sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column('knowledge_bases', 'allowed_models')
    op.drop_column('knowledge_bases', 'chat_effort')
    op.drop_column('chats', 'effort')
    op.drop_column('chats', 'model')
