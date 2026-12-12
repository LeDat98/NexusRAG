"""Deep Research (L6): per-workspace web search / code execution policies

Revision ID: c4e8a1f2b9d3
Revises: 9b3f1c7d2e40
Create Date: 2026-12-10 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c4e8a1f2b9d3'
down_revision: Union[str, Sequence[str], None] = '9b3f1c7d2e40'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('knowledge_bases', sa.Column('allow_web_search', sa.Boolean(), nullable=False,
                                               server_default=sa.false()))
    op.add_column('knowledge_bases', sa.Column('allow_code_execution', sa.Boolean(), nullable=False,
                                               server_default=sa.false()))
    op.add_column('knowledge_bases', sa.Column('web_allowed_domains', sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column('knowledge_bases', 'web_allowed_domains')
    op.drop_column('knowledge_bases', 'allow_code_execution')
    op.drop_column('knowledge_bases', 'allow_web_search')
