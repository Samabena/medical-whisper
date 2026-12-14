"""quotas par plateforme et journal d'audit (API-24.2)

Revision ID: e4b8c2f6a173
Revises: d7a3e1b5c829
Create Date: 2026-12-14 11:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e4b8c2f6a173'
down_revision: Union[str, None] = 'd7a3e1b5c829'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('accounts') as batch:
        batch.add_column(sa.Column('quota_sessions_jour', sa.Integer(), nullable=True))
        batch.add_column(sa.Column('max_sessions_simultanees', sa.Integer(), nullable=True))
    op.create_table(
        'audit_events',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('account_id', sa.Integer(), sa.ForeignKey('accounts.id'), nullable=False),
        sa.Column('action', sa.String(length=64), nullable=False),
        sa.Column('acteur', sa.String(length=32), nullable=False),
        sa.Column('cible', sa.String(length=120), nullable=False, server_default=''),
        sa.Column('details', sa.JSON(), nullable=False),
        sa.Column('horodatage', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_audit_events_account_id', 'audit_events', ['account_id'])


def downgrade() -> None:
    op.drop_index('ix_audit_events_account_id', table_name='audit_events')
    op.drop_table('audit_events')
    with op.batch_alter_table('accounts') as batch:
        batch.drop_column('max_sessions_simultanees')
        batch.drop_column('quota_sessions_jour')
