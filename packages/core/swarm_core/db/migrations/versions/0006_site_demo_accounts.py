"""public site: each user's Bybit demo account (sealed API key)

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-21 22:00:00
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "site_demo_accounts",
        sa.Column("user_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("site_users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("name", sa.String(length=40), nullable=False),
        sa.Column("key_hint", sa.String(length=16), nullable=False),
        sa.Column("sealed", sa.Text(), nullable=False),
        sa.Column("bybit_uid", sa.String(length=32), nullable=False, unique=True),
        sa.Column("ip_bound", sa.Boolean(), nullable=False),
        sa.Column("key_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("equity", sa.Numeric(precision=38, scale=12), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("site_demo_accounts")
