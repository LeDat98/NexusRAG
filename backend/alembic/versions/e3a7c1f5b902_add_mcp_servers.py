"""MCP servers, their tools and the calls made to them (F4)

Revision ID: e3a7c1f5b902
Revises: d9f4b2c6e813
Create Date: 2026-12-11 23:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e3a7c1f5b902'
down_revision: Union[str, Sequence[str], None] = 'd9f4b2c6e813'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'mcp_servers',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('workspace_id', sa.Integer(), sa.ForeignKey('knowledge_bases.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('name', sa.String(32), nullable=False),
        sa.Column('url', sa.String(2000), nullable=False),
        sa.Column('auth_header', sa.String(100), nullable=True),
        sa.Column('auth_value_enc', sa.Text(), nullable=True),
        sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('min_role', sa.String(10), nullable=False, server_default='editor'),
        sa.Column('server_name', sa.String(200), nullable=True),
        sa.Column('server_version', sa.String(100), nullable=True),
        sa.Column('last_checked_at', sa.DateTime(), nullable=True),
        sa.Column('last_error', sa.String(500), nullable=True),
        sa.Column('created_by', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.UniqueConstraint('workspace_id', 'name', name='uq_mcp_servers_workspace_name'),
    )
    op.create_index('ix_mcp_servers_workspace_id', 'mcp_servers', ['workspace_id'])
    op.create_table(
        'mcp_tools',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('server_id', sa.Integer(), sa.ForeignKey('mcp_servers.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('name', sa.String(128), nullable=False),
        sa.Column('definition', sa.JSON(), nullable=False),
        sa.Column('def_hash', sa.String(64), nullable=False),
        sa.Column('reviewed', sa.JSON(), nullable=True),
        sa.Column('reviewed_hash', sa.String(64), nullable=True),
        sa.Column('policy', sa.String(8), nullable=False, server_default='off'),
        sa.Column('status', sa.String(10), nullable=False, server_default='ok'),
        sa.Column('flags', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.UniqueConstraint('server_id', 'name', name='uq_mcp_tools_server_name'),
    )
    op.create_index('ix_mcp_tools_server_id', 'mcp_tools', ['server_id'])
    op.create_table(
        'mcp_calls',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('workspace_id', sa.Integer(), sa.ForeignKey('knowledge_bases.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('server_id', sa.Integer(), sa.ForeignKey('mcp_servers.id', ondelete='SET NULL'),
                  nullable=True),
        sa.Column('chat_id', sa.Integer(), sa.ForeignKey('chats.id', ondelete='CASCADE'), nullable=True),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('server_name', sa.String(32), nullable=False),
        sa.Column('tool_name', sa.String(128), nullable=False),
        sa.Column('args', sa.JSON(), nullable=True),
        sa.Column('ask_reason', sa.String(20), nullable=True),
        sa.Column('status', sa.String(10), nullable=False, server_default='pending'),
        sa.Column('ok', sa.Boolean(), nullable=True),
        sa.Column('ms', sa.Integer(), nullable=True),
        sa.Column('result_chars', sa.Integer(), nullable=True),
        sa.Column('error', sa.String(300), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('decided_at', sa.DateTime(), nullable=True),
    )
    for col in ('workspace_id', 'server_id', 'chat_id', 'user_id'):
        op.create_index(f'ix_mcp_calls_{col}', 'mcp_calls', [col])


def downgrade() -> None:
    op.drop_table('mcp_calls')
    op.drop_table('mcp_tools')
    op.drop_table('mcp_servers')
