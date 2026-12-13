"""clés et sessions sandbox (API-24.3)

Revision ID: f1c9d3a7b265
Revises: e4b8c2f6a173
Create Date: 2026-12-14 14:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'f1c9d3a7b265'
down_revision: Union[str, None] = 'e4b8c2f6a173'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('api_keys') as batch:
        batch.add_column(sa.Column('sandbox', sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table('live_sessions') as batch:
        batch.add_column(sa.Column('sandbox', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table('live_sessions') as batch:
        batch.drop_column('sandbox')
    with op.batch_alter_table('api_keys') as batch:
        batch.drop_column('sandbox')
