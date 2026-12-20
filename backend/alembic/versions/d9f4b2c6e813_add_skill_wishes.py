"""Skill wishes: wishes about how to answer, for proactive skill suggestions

Revision ID: d9f4b2c6e813
Revises: c7d2a9e4f106
Create Date: 2026-12-11 20:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd9f4b2c6e813'
down_revision: Union[str, Sequence[str], None] = 'c7d2a9e4f106'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'skill_wishes',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('message_id', sa.Integer(), sa.ForeignKey('chat_messages.id', ondelete='CASCADE'),
                  nullable=False, unique=True),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('workspace_id', sa.Integer(), sa.ForeignKey('knowledge_bases.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('chat_id', sa.Integer(), sa.ForeignKey('chats.id', ondelete='CASCADE'), nullable=True),
        sa.Column('state', sa.String(10), nullable=False, server_default='skip'),
        sa.Column('wish', sa.Text(), nullable=True),
        sa.Column('lasting', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('covered_by', sa.String(64), nullable=True),
        sa.Column('embedding', sa.LargeBinary(), nullable=True),
        sa.Column('group_id', sa.Integer(), nullable=True),
        sa.Column('suggestion', sa.String(10), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_skill_wishes_user_id', 'skill_wishes', ['user_id'])
    op.create_index('ix_skill_wishes_workspace_id', 'skill_wishes', ['workspace_id'])
    op.create_index('ix_skill_wishes_chat_id', 'skill_wishes', ['chat_id'])
    op.create_index('ix_skill_wishes_group_id', 'skill_wishes', ['group_id'])


def downgrade() -> None:
    op.drop_table('skill_wishes')
