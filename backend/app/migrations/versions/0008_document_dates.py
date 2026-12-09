"""Last-update date of each document, for outdated-information hints.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-09 20:16:28.327510
"""

from alembic import op
import sqlalchemy as sa


revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('documents', schema=None) as batch_op:
        batch_op.add_column(sa.Column('document_date', sa.String(length=10), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('documents', schema=None) as batch_op:
        batch_op.drop_column('document_date')
