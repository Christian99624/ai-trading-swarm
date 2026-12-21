"""public site: the swarm trades on users' demo accounts

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-21 23:00:00
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

PRICE = sa.Numeric(precision=38, scale=12)


def upgrade() -> None:
    t = "site_demo_accounts"
    op.add_column(t, sa.Column("trading", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column(t, sa.Column("trading_since", sa.DateTime(timezone=True), nullable=True))
    op.add_column(t, sa.Column("stop_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(t, sa.Column("risk_pct", sa.Numeric(5, 2), nullable=False, server_default="0.5"))
    op.add_column(t, sa.Column("daily_loss_pct", sa.Numeric(5, 2), nullable=False, server_default="3"))
    op.add_column(t, sa.Column("state", postgresql.JSONB(), nullable=False, server_default="{}"))
    op.create_table(
        "site_trades",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("site_users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("bybit_uid", sa.String(length=32), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("symbol", sa.String(length=64), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("qty", PRICE, nullable=False),
        sa.Column("source_qty", PRICE, nullable=False),
        sa.Column("entry_price", PRICE, nullable=True),
        sa.Column("stop_loss", PRICE, nullable=True),
        sa.Column("take_profit", PRICE, nullable=True),
        sa.Column("close_try", sa.Integer(), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("exit_price", PRICE, nullable=True),
        sa.Column("realized_pnl", PRICE, nullable=True),
        sa.UniqueConstraint("user_id", "bybit_uid", "source_id", name="uq_site_trades_source"),
    )
    op.create_index("ix_site_trades_user", "site_trades", ["user_id", "opened_at"])


def downgrade() -> None:
    op.drop_table("site_trades")
    for c in ("state", "daily_loss_pct", "risk_pct", "stop_at", "trading_since", "trading"):
        op.drop_column("site_demo_accounts", c)
