"""Add document_chunks (lexical / BM25 index of chunk text)

Revision ID: 5c2d8e1f4a90
Revises: 3a1f9c2e7b10
Create Date: 2026-12-09 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = '5c2d8e1f4a90'
down_revision: Union[str, Sequence[str], None] = '3a1f9c2e7b10'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'document_chunks',
        sa.Column('id', sa.String(length=100), primary_key=True),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('workspace_id', sa.Integer(), sa.ForeignKey('knowledge_bases.id', ondelete='CASCADE'), nullable=False),
        sa.Column('chunk_index', sa.Integer(), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('context', sa.Text(), nullable=True),
        sa.Column('metadata', postgresql.JSONB(), nullable=False),
        sa.Column(
            'tsv', postgresql.TSVECTOR(),
            sa.Computed("to_tsvector('simple', coalesce(context, '') || ' ' || content)", persisted=True),
        ),
        if_not_exists=True,
    )
    op.create_index('ix_document_chunks_document_id', 'document_chunks', ['document_id'], if_not_exists=True)
    op.create_index('ix_document_chunks_workspace_id', 'document_chunks', ['workspace_id'], if_not_exists=True)
    op.create_index('ix_document_chunks_tsv', 'document_chunks', ['tsv'], postgresql_using='gin', if_not_exists=True)


def downgrade() -> None:
    op.drop_table('document_chunks')
