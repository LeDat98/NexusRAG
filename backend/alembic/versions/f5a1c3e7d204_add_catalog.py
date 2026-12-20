"""The organization's catalog of skills and connectors (F5)

Revision ID: f5a1c3e7d204
Revises: e3a7c1f5b902
Create Date: 2026-12-12 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'f5a1c3e7d204'
down_revision: Union[str, Sequence[str], None] = 'e3a7c1f5b902'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'catalog_items',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('kind', sa.String(16), nullable=False, server_default='skill'),
        sa.Column('name', sa.String(64), nullable=False),
        sa.Column('submitted_by', sa.Integer(), nullable=True),
        sa.Column('published_version_id', sa.Integer(), nullable=True),
        sa.Column('taken_down_at', sa.DateTime(), nullable=True),
        sa.Column('taken_down_by', sa.Integer(), nullable=True),
        sa.Column('takedown_reason', sa.String(1000), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.UniqueConstraint('kind', 'name', name='uq_catalog_items_kind_name'),
    )
    op.create_table(
        'catalog_versions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('item_id', sa.Integer(), sa.ForeignKey('catalog_items.id', ondelete='CASCADE'), nullable=False),
        sa.Column('number', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(10), nullable=False, server_default='pending'),
        sa.Column('snapshot', sa.JSON(), nullable=False),
        sa.Column('content_hash', sa.String(64), nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('submitted_by', sa.Integer(), nullable=True),
        sa.Column('submitted_at', sa.DateTime(), nullable=True),
        sa.Column('source_workspace_id', sa.Integer(), nullable=True),
        sa.Column('source_skill_id', sa.Integer(), nullable=True),
        sa.Column('reviewed_by', sa.Integer(), nullable=True),
        sa.Column('reviewed_at', sa.DateTime(), nullable=True),
        sa.Column('review_note', sa.String(2000), nullable=True),
        sa.UniqueConstraint('item_id', 'number', name='uq_catalog_versions_item_number'),
    )
    op.create_index('ix_catalog_versions_item_id', 'catalog_versions', ['item_id'])
    op.create_index('ix_catalog_versions_status', 'catalog_versions', ['status'])
    op.add_column('skills', sa.Column('catalog_item_id', sa.Integer(),
                                      sa.ForeignKey('catalog_items.id', ondelete='SET NULL'), nullable=True))
    op.add_column('skills', sa.Column('catalog_version_id', sa.Integer(),
                                      sa.ForeignKey('catalog_versions.id', ondelete='SET NULL'), nullable=True))
    op.add_column('skills', sa.Column('catalog_hash', sa.String(64), nullable=True))
    op.create_index('ix_skills_catalog_item_id', 'skills', ['catalog_item_id'])
    op.add_column('mcp_servers', sa.Column('catalog_item_id', sa.Integer(),
                                           sa.ForeignKey('catalog_items.id', ondelete='SET NULL'), nullable=True))


def downgrade() -> None:
    op.drop_column('mcp_servers', 'catalog_item_id')
    op.drop_index('ix_skills_catalog_item_id', table_name='skills')
    op.drop_column('skills', 'catalog_hash')
    op.drop_column('skills', 'catalog_version_id')
    op.drop_column('skills', 'catalog_item_id')
    op.drop_index('ix_catalog_versions_status', table_name='catalog_versions')
    op.drop_index('ix_catalog_versions_item_id', table_name='catalog_versions')
    op.drop_table('catalog_versions')
    op.drop_table('catalog_items')
