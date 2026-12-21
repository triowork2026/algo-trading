"""latest_prices: cross-process last-price table for the market worker

Revision ID: 0003
Revises: 0002
"""
from alembic import op
import sqlalchemy as sa

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('latest_prices',
                    sa.Column('broker_token', sa.String(length=32), primary_key=True),
                    sa.Column('price', sa.Numeric(precision=18, scale=4), nullable=False),
                    sa.Column('price_ts', sa.DateTime(timezone=True), nullable=False),
                    sa.Column('received_at', sa.DateTime(timezone=True), nullable=False))


def downgrade() -> None:
    op.drop_table('latest_prices')
