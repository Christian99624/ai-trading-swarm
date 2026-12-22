"""public site: each user chooses which of the swarm's strategies trade on their account

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-21 23:30:00
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("site_demo_accounts", sa.Column("strategies", postgresql.JSONB(none_as_null=True), nullable=True))
    op.add_column("site_trades", sa.Column("strategy", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("site_trades", "strategy")
    op.drop_column("site_demo_accounts", "strategies")
