"""Record which model already extracted LLM statements from each chunk.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-07 21:18:00.591745
"""

from alembic import op
import sqlalchemy as sa


revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('chunks', schema=None) as batch_op:
        batch_op.add_column(sa.Column('llm_extraction_model', sa.String(length=150), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('chunks', schema=None) as batch_op:
        batch_op.drop_column('llm_extraction_model')
