"""Prompt library: saved prompts and the question log behind frequent questions

Revision ID: b5e1f7c3d920
Revises: a8d2e5f1c374
Create Date: 2026-12-11 16:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b5e1f7c3d920'
down_revision: Union[str, Sequence[str], None] = 'a8d2e5f1c374'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'saved_prompts',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('workspace_id', sa.Integer(), sa.ForeignKey('knowledge_bases.id', ondelete='CASCADE'),
                  nullable=True),
        sa.Column('title', sa.String(120), nullable=True),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('norm_key', sa.String(512), nullable=False),
        sa.Column('use_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('last_used_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_saved_prompts_user_id', 'saved_prompts', ['user_id'])
    op.create_index('ix_saved_prompts_workspace_id', 'saved_prompts', ['workspace_id'])
    op.create_table(
        'question_log',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('message_id', sa.Integer(), sa.ForeignKey('chat_messages.id', ondelete='CASCADE'),
                  nullable=False, unique=True),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('workspace_id', sa.Integer(), sa.ForeignKey('knowledge_bases.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('norm_key', sa.String(512), nullable=False),
        sa.Column('embedding', sa.LargeBinary(), nullable=True),
        sa.Column('embedding_folded', sa.LargeBinary(), nullable=True),
        sa.Column('cluster_id', sa.Integer(), nullable=True),
        sa.Column('excluded', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('created_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_question_log_user_id', 'question_log', ['user_id'])
    op.create_index('ix_question_log_workspace_id', 'question_log', ['workspace_id'])
    op.create_index('ix_question_log_cluster_id', 'question_log', ['cluster_id'])


def downgrade() -> None:
    op.drop_index('ix_question_log_cluster_id', table_name='question_log')
    op.drop_index('ix_question_log_workspace_id', table_name='question_log')
    op.drop_index('ix_question_log_user_id', table_name='question_log')
    op.drop_table('question_log')
    op.drop_index('ix_saved_prompts_workspace_id', table_name='saved_prompts')
    op.drop_index('ix_saved_prompts_user_id', table_name='saved_prompts')
    op.drop_table('saved_prompts')
