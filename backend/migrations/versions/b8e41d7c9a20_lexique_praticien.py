"""lexique propre à chaque médecin + pseudonyme et compteurs de session (INNO-19.2)

Revision ID: b8e41d7c9a20
Revises: a3f9c2d41b07
Create Date: 2026-12-09 18:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b8e41d7c9a20'
down_revision: Union[str, None] = 'a3f9c2d41b07'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('live_sessions') as batch:
        batch.add_column(sa.Column('practitioner_id', sa.String(length=64), nullable=True))
        batch.add_column(sa.Column('nb_epellations', sa.Integer(), nullable=False, server_default='0'))
        batch.add_column(sa.Column('nb_corrections', sa.Integer(), nullable=False, server_default='0'))
        batch.create_index('ix_live_sessions_practitioner_id', ['practitioner_id'])

    op.create_table(
        'practitioner_terms',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('account_id', sa.Integer(), nullable=False),
        sa.Column('practitioner_id', sa.String(length=64), nullable=False),
        sa.Column('term', sa.String(length=120), nullable=False),
        sa.Column('term_norm', sa.String(length=120), nullable=False),
        sa.Column('domain', sa.String(length=20), nullable=False),
        sa.Column('source', sa.String(length=20), nullable=False),
        sa.Column('statut', sa.String(length=20), nullable=False, server_default='propose'),
        sa.Column('occurrences', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('cree_a', sa.DateTime(timezone=True), nullable=False),
        sa.Column('maj_a', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('account_id', 'practitioner_id', 'term_norm', name='uq_practitioner_term'),
    )
    op.create_index('ix_practitioner_terms_account_id', 'practitioner_terms', ['account_id'])
    op.create_index('ix_practitioner_terms_practitioner_id', 'practitioner_terms', ['practitioner_id'])


def downgrade() -> None:
    op.drop_index('ix_practitioner_terms_practitioner_id', table_name='practitioner_terms')
    op.drop_index('ix_practitioner_terms_account_id', table_name='practitioner_terms')
    op.drop_table('practitioner_terms')
    with op.batch_alter_table('live_sessions') as batch:
        batch.drop_index('ix_live_sessions_practitioner_id')
        batch.drop_column('nb_corrections')
        batch.drop_column('nb_epellations')
        batch.drop_column('practitioner_id')
