"""Unsupported-claim detection: evidence checks for capability claims.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-08 01:47:35.961209
"""

from alembic import op
import sqlalchemy as sa


revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('evidence_checks',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('project_id', sa.String(length=36), nullable=False),
    sa.Column('claim_id', sa.String(length=36), nullable=False),
    sa.Column('run_id', sa.String(length=36), nullable=True),
    sa.Column('model', sa.String(length=150), nullable=False),
    sa.Column('verdict', sa.String(length=20), nullable=False),
    sa.Column('confidence', sa.Float(), nullable=False),
    sa.Column('explanation', sa.Text(), nullable=False),
    sa.Column('evidence', sa.JSON(), nullable=True),
    sa.Column('cited_excerpt', sa.Integer(), nullable=True),
    sa.Column('status', sa.String(length=30), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['claim_id'], ['claims.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('claim_id', 'model', name='uq_evidence_check')
    )
    with op.batch_alter_table('evidence_checks', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_evidence_checks_project_id'), ['project_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('evidence_checks', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_evidence_checks_project_id'))

    op.drop_table('evidence_checks')