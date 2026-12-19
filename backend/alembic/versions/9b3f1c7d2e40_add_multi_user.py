"""Multi-user (L5): users, api_tokens, workspace_members, document_grants,
audit_logs, usage_records; access columns on documents, knowledge_bases and
chat_messages

Revision ID: 9b3f1c7d2e40
Revises: 7d4e2a9b1c55
Create Date: 2026-12-10 04:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '9b3f1c7d2e40'
down_revision: Union[str, Sequence[str], None] = '7d4e2a9b1c55'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'users',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('email', sa.String(320), nullable=False, unique=True, index=True),
        sa.Column('name', sa.String(200), nullable=False, server_default=''),
        sa.Column('password_hash', sa.String(300), nullable=True),
        sa.Column('is_admin', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('auth_provider', sa.String(20), nullable=False, server_default='local'),
        sa.Column('oidc_subject', sa.String(300), nullable=True, unique=True),
        sa.Column('token_version', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('monthly_budget_usd', sa.Float(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('last_login_at', sa.DateTime(), nullable=True),
    )
    op.create_table(
        'api_tokens',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('name', sa.String(100), nullable=False),
        sa.Column('token_hash', sa.String(64), nullable=False, unique=True, index=True),
        sa.Column('prefix', sa.String(16), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=True),
        sa.Column('last_used_at', sa.DateTime(), nullable=True),
        sa.Column('revoked', sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_table(
        'workspace_members',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('workspace_id', sa.Integer(), sa.ForeignKey('knowledge_bases.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('role', sa.String(10), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('workspace_id', 'user_id', name='uq_workspace_member'),
    )
    op.create_table(
        'document_grants',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('document_id', 'user_id', name='uq_document_grant'),
    )
    op.create_table(
        'audit_logs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('ts', sa.DateTime(), nullable=False, index=True),
        sa.Column('user_id', sa.Integer(), nullable=True, index=True),
        sa.Column('actor', sa.String(320), nullable=False),
        sa.Column('action', sa.String(200), nullable=False),
        sa.Column('method', sa.String(10), nullable=False),
        sa.Column('path', sa.String(500), nullable=False),
        sa.Column('status_code', sa.Integer(), nullable=False),
        sa.Column('workspace_id', sa.Integer(), nullable=True, index=True),
        sa.Column('resource', sa.String(100), nullable=True),
        sa.Column('ip', sa.String(64), nullable=True),
        sa.Column('user_agent', sa.String(300), nullable=True),
        sa.Column('details', sa.JSON(), nullable=True),
    )
    op.create_table(
        'usage_records',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('ts', sa.DateTime(), nullable=False, index=True),
        sa.Column('user_id', sa.Integer(), nullable=True, index=True),
        sa.Column('workspace_id', sa.Integer(), nullable=True, index=True),
        sa.Column('kind', sa.String(30), nullable=False),
        sa.Column('model', sa.String(100), nullable=True),
        sa.Column('input_tokens', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('output_tokens', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('cache_read_tokens', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('cache_write_tokens', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('cost_usd', sa.Float(), nullable=False, server_default='0'),
        sa.Column('note', sa.Text(), nullable=True),
    )
    for table, column in COLUMNS:
        op.add_column(table, column.copy())


def downgrade() -> None:
    for table, column in reversed(COLUMNS):
        op.drop_column(table, column.name)
    for table in ('usage_records', 'audit_logs', 'document_grants', 'workspace_members',
                  'api_tokens', 'users'):
        op.drop_table(table)


COLUMNS = [
    ('documents', sa.Column('access', sa.String(20), nullable=False, server_default='workspace')),
    ('documents', sa.Column('uploaded_by', sa.Integer(), nullable=True)),
    ('chat_messages', sa.Column('user_id', sa.Integer(), nullable=True, index=True)),
    ('knowledge_bases', sa.Column('chat_provider', sa.String(20), nullable=True)),
    ('knowledge_bases', sa.Column('chat_model', sa.String(100), nullable=True)),
    ('knowledge_bases', sa.Column('chat_api_key_enc', sa.Text(), nullable=True)),
    ('knowledge_bases', sa.Column('monthly_budget_usd', sa.Float(), nullable=True)),
    ('knowledge_bases', sa.Column('redact_pii_at_index', sa.Boolean(), nullable=False, server_default=sa.false())),
    ('knowledge_bases', sa.Column('retention_days', sa.Integer(), nullable=True)),
    ('knowledge_bases', sa.Column('created_by', sa.Integer(), nullable=True)),
]
