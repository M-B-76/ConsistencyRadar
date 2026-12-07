"""Record which analysis run created and which resolved each finding.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-07 21:35:32.111822
"""

from alembic import op
import sqlalchemy as sa


revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('findings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('run_id', sa.String(length=36), nullable=True))
        batch_op.add_column(sa.Column('resolved_run_id', sa.String(length=36), nullable=True))
        batch_op.create_index(batch_op.f('ix_findings_run_id'), ['run_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('findings', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_findings_run_id'))
        batch_op.drop_column('resolved_run_id')
        batch_op.drop_column('run_id')
