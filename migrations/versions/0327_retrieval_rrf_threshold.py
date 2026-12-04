"""工作区检索参数增加纯 RRF 模式阈值。

Revision ID: 0327
Revises: 0326

精排未配置或降级时按 RRF 分数过滤证据；阈值按工作区可调（Q12 A），默认 0 表示不过滤。
"""

import sqlalchemy as sa
from alembic import op

revision = "0327"
down_revision = "0326"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "retrieval_settings",
        sa.Column("rrf_min_score", sa.Float(), nullable=False, server_default="0"),
    )
    op.create_check_constraint(
        "ck_retrieval_settings_rrf_min_score",
        "retrieval_settings",
        "rrf_min_score >= 0 AND rrf_min_score <= 1",
    )


def downgrade() -> None:
    op.drop_constraint("ck_retrieval_settings_rrf_min_score", "retrieval_settings", type_="check")
    op.drop_column("retrieval_settings", "rrf_min_score")
