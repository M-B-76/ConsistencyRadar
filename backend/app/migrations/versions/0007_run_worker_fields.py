"""Worker execution of analysis runs: attempts, cancellation, worker id.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-09 20:12:59.671394
"""

from alembic import op
import sqlalchemy as sa


revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('analysis_runs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('attempts', sa.Integer(), server_default='0', nullable=False))
        batch_op.add_column(sa.Column('cancel_requested', sa.Boolean(), server_default=sa.false(), nullable=False))
        batch_op.add_column(sa.Column('worker_id', sa.String(length=100), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('analysis_runs', schema=None) as batch_op:
        batch_op.drop_column('worker_id')
        batch_op.drop_column('cancel_requested')
        batch_op.drop_column('attempts')
