"""Many chats per workspace (D1): chats table, chat_messages.chat_id

Existing messages move into one chat per workspace and user, titled after
the first question.

Revision ID: e1b6c0d4a7f2
Revises: d7a3f9c2e815
Create Date: 2026-12-11 11:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e1b6c0d4a7f2'
down_revision: Union[str, Sequence[str], None] = 'd7a3f9c2e815'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Kept here (not imported from the app) so this revision never changes.
BACKFILL_SQL = (
    """
    INSERT INTO chats (workspace_id, user_id, title, title_source, created_at, updated_at)
    SELECT g.workspace_id, g.user_id,
           CASE WHEN COALESCE(q.t, '') = '' THEN 'Earlier conversation'
                WHEN LENGTH(q.t) <= 60 THEN q.t
                WHEN POSITION(' ' IN LEFT(q.t, 61)) > 0
                    THEN RTRIM(REGEXP_REPLACE(LEFT(q.t, 61), '\\s+\\S*$', ''), ' ,.;:-') || '…'
                ELSE LEFT(q.t, 60) || '…' END,
           'auto', g.first_at, g.last_at
    FROM (
        SELECT workspace_id, user_id, MIN(created_at) AS first_at, MAX(created_at) AS last_at
        FROM chat_messages WHERE chat_id IS NULL
        GROUP BY workspace_id, user_id
    ) g
    LEFT JOIN LATERAL (
        SELECT BTRIM(REGEXP_REPLACE(f.content, '\\s+', ' ', 'g')) AS t
        FROM chat_messages f
        WHERE f.chat_id IS NULL AND f.role = 'user'
          AND f.workspace_id = g.workspace_id AND f.user_id IS NOT DISTINCT FROM g.user_id
        ORDER BY f.created_at, f.id LIMIT 1
    ) q ON TRUE
    """,
    """
    UPDATE chat_messages m SET chat_id = (
        SELECT MAX(c.id) FROM chats c
        WHERE c.workspace_id = m.workspace_id AND c.user_id IS NOT DISTINCT FROM m.user_id
    )
    WHERE m.chat_id IS NULL
    """,
)


def upgrade() -> None:
    op.create_table(
        'chats',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('workspace_id', sa.Integer(),
                  sa.ForeignKey('knowledge_bases.id', ondelete='CASCADE'), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('title', sa.String(200), nullable=False),
        sa.Column('title_source', sa.String(10), nullable=False, server_default='auto'),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_chats_id', 'chats', ['id'])
    op.create_index('ix_chats_workspace_id', 'chats', ['workspace_id'])
    op.create_index('ix_chats_user_id', 'chats', ['user_id'])
    op.create_index('ix_chats_updated_at', 'chats', ['updated_at'])
    op.add_column('chat_messages', sa.Column(
        'chat_id', sa.Integer(), sa.ForeignKey('chats.id', ondelete='CASCADE'), nullable=True))
    op.create_index('ix_chat_messages_chat_id', 'chat_messages', ['chat_id'])
    for stmt in BACKFILL_SQL:
        op.execute(stmt)


def downgrade() -> None:
    op.drop_index('ix_chat_messages_chat_id', table_name='chat_messages')
    op.drop_column('chat_messages', 'chat_id')
    op.drop_table('chats')
