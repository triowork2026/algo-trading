"""protective bracket orders: stop/target/protection/legs on orders, price_estimated on trades

Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('orders', sa.Column('stop_price', sa.Numeric(precision=18, scale=4), nullable=True))
    op.add_column('orders', sa.Column('target_price', sa.Numeric(precision=18, scale=4), nullable=True))
    op.add_column('orders', sa.Column('protection', sa.String(length=12), nullable=False, server_default='none'))
    op.add_column('orders', sa.Column('legs', postgresql.JSONB(), nullable=False, server_default='{}'))
    op.create_index('ix_orders_protection', 'orders', ['protection'])
    op.add_column('trades', sa.Column('price_estimated', sa.Boolean(), nullable=False, server_default=sa.text('false')))


def downgrade() -> None:
    op.drop_column('trades', 'price_estimated')
    op.drop_index('ix_orders_protection', table_name='orders')
    for c in ('legs', 'protection', 'target_price', 'stop_price'):
        op.drop_column('orders', c)
