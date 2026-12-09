"""Add ingestion_jobs (durable document processing queue)

Revision ID: 3a1f9c2e7b10
Revises: 2047460692d0
Create Date: 2026-12-09 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '3a1f9c2e7b10'
down_revision: Union[str, Sequence[str], None] = '2047460692d0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'ingestion_jobs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('workspace_id', sa.Integer(), sa.ForeignKey('knowledge_bases.id', ondelete='CASCADE'), nullable=False),
        sa.Column('kind', sa.String(length=20), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('max_attempts', sa.Integer(), nullable=False),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('usage', sa.JSON(), nullable=True),
        sa.Column('worker_id', sa.String(length=100), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('run_after', sa.DateTime(), nullable=False),
        sa.Column('started_at', sa.DateTime(), nullable=True),
        sa.Column('heartbeat_at', sa.DateTime(), nullable=True),
        sa.Column('finished_at', sa.DateTime(), nullable=True),
        if_not_exists=True,
    )
    op.create_index('ix_ingestion_jobs_claim', 'ingestion_jobs', ['status', 'run_after', 'id'], if_not_exists=True)
    op.create_index('ix_ingestion_jobs_document_id', 'ingestion_jobs', ['document_id'], if_not_exists=True)
    op.create_index('ix_ingestion_jobs_workspace_id', 'ingestion_jobs', ['workspace_id'], if_not_exists=True)
    op.create_index(
        'uq_ingestion_jobs_active_document', 'ingestion_jobs', ['document_id'],
        unique=True, postgresql_where=sa.text("status IN ('queued', 'running')"),
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_table('ingestion_jobs')
