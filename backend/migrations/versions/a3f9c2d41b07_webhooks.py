"""webhooks : points de livraison (secret chiffré) et journal des livraisons (EPIC 16)

Revision ID: a3f9c2d41b07
Revises: 70002aa1f713
Create Date: 2026-12-09 12:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a3f9c2d41b07'
down_revision: Union[str, None] = '70002aa1f713'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'webhook_endpoints',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('account_id', sa.Integer(), nullable=False),
        sa.Column('url', sa.String(length=2048), nullable=False),
        sa.Column('secret_chiffre', sa.Text(), nullable=False),
        sa.Column('secret_precedent_chiffre', sa.Text(), nullable=True),
        sa.Column('events', sa.JSON(), nullable=False, server_default='[]'),
        sa.Column('mode', sa.String(length=10), nullable=False, server_default='leger'),
        sa.Column('actif', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('cree_a', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        op.f('ix_webhook_endpoints_account_id'), 'webhook_endpoints', ['account_id'], unique=True
    )
    op.create_table(
        'webhook_deliveries',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('event_id', sa.String(length=64), nullable=False),
        sa.Column('account_id', sa.Integer(), nullable=False),
        sa.Column('event_type', sa.String(length=40), nullable=False),
        sa.Column('session_id', sa.String(length=36), nullable=True),
        sa.Column('statut', sa.String(length=20), nullable=False, server_default='pending'),
        sa.Column('tentatives', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('derniere_erreur', sa.String(length=255), nullable=False, server_default=''),
        sa.Column('prochain_essai', sa.DateTime(timezone=True), nullable=True),
        sa.Column('cree_a', sa.DateTime(timezone=True), nullable=False),
        sa.Column('maj_a', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('event_id'),
    )
    op.create_index(
        op.f('ix_webhook_deliveries_account_id'), 'webhook_deliveries', ['account_id'], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_webhook_deliveries_account_id'), table_name='webhook_deliveries')
    op.drop_table('webhook_deliveries')
    op.drop_index(op.f('ix_webhook_endpoints_account_id'), table_name='webhook_endpoints')
    op.drop_table('webhook_endpoints')
