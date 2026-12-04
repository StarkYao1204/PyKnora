"""会话令牌摘要唯一索引。

Revision ID: 0326
Revises: 0325

每个已登录请求都按 token_hash 等值查询会话；此前该列没有索引，Postgres 上是全表扫描。
"""

from alembic import op

revision = "0326"
down_revision = "0325"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("uq_auth_sessions_token_hash", "auth_sessions", ["token_hash"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_auth_sessions_token_hash", table_name="auth_sessions")
