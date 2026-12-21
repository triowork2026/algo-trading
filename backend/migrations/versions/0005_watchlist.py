"""watchlist_items for the Market Watch page

Revision ID: 0005
Revises: 0004
"""
from alembic import op
import sqlalchemy as sa

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('watchlist_items',
                    sa.Column('id', sa.Uuid(), primary_key=True),
                    sa.Column('user_id', sa.Uuid(), sa.ForeignKey('users.id'), nullable=False),
                    sa.Column('instrument_id', sa.Uuid(), sa.ForeignKey('instruments.id'), nullable=False),
                    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
                    sa.UniqueConstraint('user_id', 'instrument_id'))
    op.create_index('ix_watchlist_items_user_id', 'watchlist_items', ['user_id'])


def downgrade() -> None:
    op.drop_table('watchlist_items')
