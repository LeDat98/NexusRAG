"""Add connectors and connector_items (folder / web sources, incremental sync)

Revision ID: 7d4e2a9b1c55
Revises: 5c2d8e1f4a90
Create Date: 2026-12-09 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '7d4e2a9b1c55'
down_revision: Union[str, Sequence[str], None] = '5c2d8e1f4a90'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'connectors',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('workspace_id', sa.Integer(), sa.ForeignKey('knowledge_bases.id', ondelete='CASCADE'), nullable=False),
        sa.Column('kind', sa.String(length=20), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('config', sa.JSON(), nullable=False),
        sa.Column('schedule_minutes', sa.Integer(), nullable=False),
        sa.Column('expose_files', sa.Boolean(), nullable=False),
        sa.Column('last_sync_at', sa.DateTime(), nullable=True),
        sa.Column('last_status', sa.String(length=20), nullable=True),
        sa.Column('last_error', sa.Text(), nullable=True),
        sa.Column('last_stats', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_connectors_workspace_id', 'connectors', ['workspace_id'])
    op.create_table(
        'connector_items',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('connector_id', sa.Integer(), sa.ForeignKey('connectors.id', ondelete='CASCADE'), nullable=False),
        sa.Column('external_id', sa.String(length=2000), nullable=False),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True),
        sa.Column('content_hash', sa.String(length=64), nullable=False),
        sa.Column('synced_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('connector_id', 'external_id', name='uq_connector_item'),
    )
    op.create_index('ix_connector_items_connector_id', 'connector_items', ['connector_id'])


def downgrade() -> None:
    op.drop_index('ix_connector_items_connector_id', table_name='connector_items')
    op.drop_table('connector_items')
    op.drop_index('ix_connectors_workspace_id', table_name='connectors')
    op.drop_table('connectors')
