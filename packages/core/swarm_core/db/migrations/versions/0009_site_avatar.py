"""public site: the colour and icon of a user's avatar

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-22 07:30:00
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("site_users", sa.Column("avatar", postgresql.JSONB(none_as_null=True), nullable=True))


def downgrade() -> None:
    op.drop_column("site_users", "avatar")
