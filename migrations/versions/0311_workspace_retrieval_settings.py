"""Persist workspace retrieval settings (top_k / min_score)."""

import sqlalchemy as sa
from alembic import op

revision = "0311"
down_revision = "0203"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "retrieval_settings",
        sa.Column("workspace_id", sa.Uuid(), primary_key=True),
        sa.Column("top_k", sa.Integer(), nullable=False),
        sa.Column("min_score", sa.Float(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("top_k >= 1 AND top_k <= 50", name="ck_retrieval_settings_top_k"),
        sa.CheckConstraint(
            "min_score >= 0 AND min_score <= 1", name="ck_retrieval_settings_min_score"
        ),
    )


def downgrade() -> None:
    op.drop_table("retrieval_settings")
