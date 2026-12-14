"""consommation des sessions : ouverture, fin, secondes d'audio (API-24.6)

Revision ID: a2d6e8f4c917
Revises: f1c9d3a7b265
Create Date: 2026-12-14 17:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a2d6e8f4c917'
down_revision: Union[str, None] = 'f1c9d3a7b265'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('live_sessions') as batch:
        batch.add_column(sa.Column('ouverte_a', sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column('terminee_a', sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column('audio_secondes', sa.Float(), nullable=False, server_default='0'))


def downgrade() -> None:
    with op.batch_alter_table('live_sessions') as batch:
        batch.drop_column('audio_secondes')
        batch.drop_column('terminee_a')
        batch.drop_column('ouverte_a')
