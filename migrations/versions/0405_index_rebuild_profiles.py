"""索引迁移计划扩展为通用重建（kind + 切片配置快照）。

Revision ID: 0405
Revises: 0404

kind=EMBEDDING 仅重嵌入；kind=FULL 按新切片配置重解析、切片、嵌入。
"""

import sqlalchemy as sa
from alembic import op

revision = "0405"
down_revision = "0404"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "embedding_migrations",
        sa.Column("kind", sa.String(length=16), nullable=False, server_default="EMBEDDING"),
    )
    op.add_column("embedding_migrations", sa.Column("from_profile", sa.JSON(), nullable=True))
    op.add_column("embedding_migrations", sa.Column("to_profile", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("embedding_migrations", "to_profile")
    op.drop_column("embedding_migrations", "from_profile")
    op.drop_column("embedding_migrations", "kind")
