"""company email account and positions

Revision ID: 0008_company_email
Revises: 0007_escalation
Create Date: 2026-12-27 05:20:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0008_company_email'
down_revision = '0007_escalation'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('orgs', sa.Column('positions', sa.JSON(), nullable=True))
    op.add_column('orgs', sa.Column('smtp_host', sa.String(length=255), nullable=True))
    op.add_column('orgs', sa.Column('smtp_port', sa.Integer(), nullable=True))
    op.add_column('orgs', sa.Column('smtp_user', sa.String(length=255), nullable=True))
    op.add_column('orgs', sa.Column('smtp_password_enc', sa.Text(), nullable=True))
    op.add_column('orgs', sa.Column('smtp_from', sa.String(length=255), nullable=True))


def downgrade() -> None:
    op.drop_column('orgs', 'smtp_from')
    op.drop_column('orgs', 'smtp_password_enc')
    op.drop_column('orgs', 'smtp_user')
    op.drop_column('orgs', 'smtp_port')
    op.drop_column('orgs', 'smtp_host')
    op.drop_column('orgs', 'positions')
