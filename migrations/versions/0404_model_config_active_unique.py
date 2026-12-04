"""同一工作区同一用途最多一个 ACTIVE 模型配置。

Revision ID: 0404
Revises: 0403
"""

import sqlalchemy as sa
from alembic import op

revision = "0404"
down_revision = "0403"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "uq_model_configs_active_per_type",
        "model_configs",
        ["workspace_id", "model_type"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )


def downgrade() -> None:
    op.drop_index("uq_model_configs_active_per_type", table_name="model_configs")
