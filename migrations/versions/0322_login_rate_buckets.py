"""Persist per-client login failure windows and cooldowns."""

import sqlalchemy as sa
from alembic import op

revision = "0322"
down_revision = "0321"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "login_rate_buckets",
        sa.Column("client_key", sa.String(64), primary_key=True),
        sa.Column("failures", sa.JSON(), nullable=False),
        sa.Column("locked_until", sa.Float(), nullable=False),
        sa.Column("expires_at", sa.Float(), nullable=False),
    )
    op.create_index("ix_login_rate_buckets_expires_at", "login_rate_buckets", ["expires_at"])


def downgrade() -> None:
    op.drop_table("login_rate_buckets")
