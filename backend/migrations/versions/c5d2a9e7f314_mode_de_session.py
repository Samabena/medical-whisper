"""mode de l'agent par session : guide, ambiant, dictee (PROD-23.1)

Revision ID: c5d2a9e7f314
Revises: b8e41d7c9a20
Create Date: 2026-12-13 22:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c5d2a9e7f314'
down_revision: Union[str, None] = 'b8e41d7c9a20'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('live_sessions') as batch:
        batch.add_column(sa.Column('mode', sa.String(length=16), nullable=False, server_default='guide'))


def downgrade() -> None:
    with op.batch_alter_table('live_sessions') as batch:
        batch.drop_column('mode')
