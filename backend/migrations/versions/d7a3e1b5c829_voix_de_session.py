"""voix choisie par la plateforme pour la session (API-24.1)

Revision ID: d7a3e1b5c829
Revises: c5d2a9e7f314
Create Date: 2026-12-14 09:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd7a3e1b5c829'
down_revision: Union[str, None] = 'c5d2a9e7f314'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('live_sessions') as batch:
        batch.add_column(sa.Column('voice', sa.String(length=32), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('live_sessions') as batch:
        batch.drop_column('voice')
