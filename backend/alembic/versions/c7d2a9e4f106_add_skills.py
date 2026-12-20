"""Skills: reusable agent instructions in the Agent Skills format

Revision ID: c7d2a9e4f106
Revises: b5e1f7c3d920
Create Date: 2026-12-11 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c7d2a9e4f106'
down_revision: Union[str, Sequence[str], None] = 'b5e1f7c3d920'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'skills',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('workspace_id', sa.Integer(), sa.ForeignKey('knowledge_bases.id', ondelete='CASCADE'),
                  nullable=True),
        sa.Column('name', sa.String(64), nullable=False),
        sa.Column('description', sa.String(1024), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('license', sa.String(200), nullable=True),
        sa.Column('compatibility', sa.String(500), nullable=True),
        sa.Column('meta', sa.JSON(), nullable=True),
        sa.Column('files', sa.JSON(), nullable=True),
        sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('source', sa.String(20), nullable=False, server_default='manual'),
        sa.Column('use_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('last_used_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_skills_user_id', 'skills', ['user_id'])
    op.create_index('ix_skills_workspace_id', 'skills', ['workspace_id'])


def downgrade() -> None:
    op.drop_index('ix_skills_workspace_id', table_name='skills')
    op.drop_index('ix_skills_user_id', table_name='skills')
    op.drop_table('skills')
