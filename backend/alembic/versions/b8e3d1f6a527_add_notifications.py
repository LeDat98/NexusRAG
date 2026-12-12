"""In-app notifications and per-user preferences (08 §11)

Revision ID: b8e3d1f6a527
Revises: a4c7e2f9d118
Create Date: 2026-12-12 20:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b8e3d1f6a527'
down_revision: Union[str, Sequence[str], None] = 'a4c7e2f9d118'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'notifications',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=True),
        sa.Column('workspace_id', sa.Integer(), sa.ForeignKey('knowledge_bases.id', ondelete='CASCADE'),
                  nullable=True),
        sa.Column('kind', sa.String(40), nullable=False),
        sa.Column('level', sa.String(10), nullable=False, server_default='info'),
        sa.Column('title', sa.String(300), nullable=False),
        sa.Column('body', sa.String(1000), nullable=True),
        sa.Column('link', sa.String(500), nullable=True),
        sa.Column('data', sa.JSON(), nullable=True),
        sa.Column('group_key', sa.String(200), nullable=True),
        sa.Column('count', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('read_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_notifications_user_created', 'notifications', ['user_id', 'created_at'])
    op.create_index('ix_notifications_group_key', 'notifications', ['group_key'])
    op.create_index('ix_notifications_workspace_id', 'notifications', ['workspace_id'])
    op.create_table(
        'user_preferences',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('owner', sa.String(40), nullable=False, unique=True),
        sa.Column('prefs', sa.JSON(), nullable=True),
        sa.Column('seen_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table('user_preferences')
    op.drop_index('ix_notifications_workspace_id', table_name='notifications')
    op.drop_index('ix_notifications_group_key', table_name='notifications')
    op.drop_index('ix_notifications_user_created', table_name='notifications')
    op.drop_table('notifications')
