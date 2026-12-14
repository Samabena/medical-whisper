"""consentement du patient en mode ambiant : méthode, moment, version du texte (OPS-25.1)

Revision ID: b7f3c1d9e482
Revises: a2d6e8f4c917
Create Date: 2026-12-14 19:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b7f3c1d9e482'
down_revision: Union[str, None] = 'a2d6e8f4c917'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('live_sessions') as batch:
        batch.add_column(sa.Column('consentement_methode', sa.String(length=16), nullable=True))
        batch.add_column(sa.Column('consentement_a', sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column('consentement_version', sa.String(length=32), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('live_sessions') as batch:
        batch.drop_column('consentement_version')
        batch.drop_column('consentement_a')
        batch.drop_column('consentement_methode')
