"""escalation recipient and priority, team member position

Revision ID: 0007_escalation
Revises: 0006_job_runner
Create Date: 2026-12-27 04:50:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0007_escalation'
down_revision = '0006_job_runner'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('exceptions', sa.Column('escalated_to_id', sa.UUID(), nullable=True))
    op.add_column('exceptions', sa.Column('escalated_to_name', sa.String(length=255), nullable=True))
    op.add_column('exceptions', sa.Column('escalated_to_email', sa.String(length=255), nullable=True))
    op.add_column('exceptions', sa.Column('priority', sa.String(length=10), nullable=True))
    op.add_column('users', sa.Column('position', sa.String(length=100), nullable=True))


def downgrade() -> None:
    op.drop_column('users', 'position')
    op.drop_column('exceptions', 'priority')
    op.drop_column('exceptions', 'escalated_to_email')
    op.drop_column('exceptions', 'escalated_to_name')
    op.drop_column('exceptions', 'escalated_to_id')
