"""positioning metrics (long/short ratios, taker buy/sell) per 5m period

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-18 17:40:00
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "positioning_metrics",
        sa.Column("venue", sa.String(length=32), nullable=False),
        sa.Column("symbol", sa.String(length=64), nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ls_account", sa.Numeric(precision=18, scale=8), nullable=True),
        sa.Column("ls_top_position", sa.Numeric(precision=18, scale=8), nullable=True),
        sa.Column("taker_buy_sell", sa.Numeric(precision=18, scale=8), nullable=True),
        sa.PrimaryKeyConstraint("venue", "symbol", "ts"),
    )
    op.execute("SELECT create_hypertable('positioning_metrics', 'ts', if_not_exists => TRUE, migrate_data => TRUE)")


def downgrade() -> None:
    op.drop_table("positioning_metrics")
