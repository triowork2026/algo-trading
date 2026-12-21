"""trailing stop: orders.trail_jump (rupee jump by which the broker-resident stop is trailed)

Revision ID: 0006
Revises: 0005
"""
from alembic import op
import sqlalchemy as sa

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('orders', sa.Column('trail_jump', sa.Numeric(precision=18, scale=4), nullable=True))


def downgrade() -> None:
    op.drop_column('orders', 'trail_jump')
