"""comité médical : médecins et avis sur les versions des référentiels (OPS-25.4)

Revision ID: c3e8a5b2d716
Revises: b7f3c1d9e482
Create Date: 2026-12-14 22:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c3e8a5b2d716'
down_revision: Union[str, None] = 'b7f3c1d9e482'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'committee_members',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('nom', sa.String(length=120), nullable=False),
        sa.Column('specialite', sa.String(length=120), nullable=False),
        sa.Column('actif', sa.Boolean(), nullable=False),
        sa.Column('cree_a', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_table(
        'committee_decisions',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('referentiel', sa.String(length=32), nullable=False),
        sa.Column('version', sa.String(length=64), nullable=False),
        sa.Column('member_id', sa.Integer(), nullable=False),
        sa.Column('approuve', sa.Boolean(), nullable=False),
        sa.Column('commentaire', sa.Text(), nullable=False),
        sa.Column('saisi_par', sa.String(length=120), nullable=False),
        sa.Column('horodatage', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['member_id'], ['committee_members.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_committee_decisions_referentiel'), 'committee_decisions', ['referentiel'])
    op.create_index(op.f('ix_committee_decisions_version'), 'committee_decisions', ['version'])


def downgrade() -> None:
    op.drop_index(op.f('ix_committee_decisions_version'), table_name='committee_decisions')
    op.drop_index(op.f('ix_committee_decisions_referentiel'), table_name='committee_decisions')
    op.drop_table('committee_decisions')
    op.drop_table('committee_members')
