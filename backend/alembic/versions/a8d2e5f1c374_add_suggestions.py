"""Grounded question suggestions: follow-ups per answer, cached starters

Revision ID: a8d2e5f1c374
Revises: f3c9a2d1b6e4
Create Date: 2026-12-11 15:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a8d2e5f1c374'
down_revision: Union[str, Sequence[str], None] = 'f3c9a2d1b6e4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('chat_messages', sa.Column('suggestions', sa.JSON(), nullable=True))
    op.create_table(
        'suggestion_sets',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('workspace_id', sa.Integer(), sa.ForeignKey('knowledge_bases.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('kind', sa.String(20), nullable=False),
        sa.Column('scope_key', sa.String(64), nullable=False),
        sa.Column('data', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.UniqueConstraint('workspace_id', 'kind', 'scope_key', name='uq_suggestion_sets_scope'),
    )
    op.create_index('ix_suggestion_sets_workspace_id', 'suggestion_sets', ['workspace_id'])


def downgrade() -> None:
    op.drop_index('ix_suggestion_sets_workspace_id', table_name='suggestion_sets')
    op.drop_table('suggestion_sets')
    op.drop_column('chat_messages', 'suggestions')
