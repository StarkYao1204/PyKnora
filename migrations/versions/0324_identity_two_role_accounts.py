"""身份模型收敛：账号状态与审核、两角色、单工作区归属，下线库级授权。

Revision ID: 0324
Revises: 0323

- users：新增账号状态（存量账号全部视为已激活）与审核信息
- workspace_members：旧角色 CONTRIBUTOR / KNOWLEDGE_USER 一律映射为 USER；
  一个账号只保留一个工作区的成员关系；删除建库标记列（建库仅管理员）
- kb_access：库级授权表整体下线
"""

import sqlalchemy as sa
from alembic import op

revision = "0324"
down_revision = "0323"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("status", sa.String(16), nullable=False, server_default="ACTIVE"),
    )
    op.add_column("users", sa.Column("reviewed_by", sa.Uuid(), nullable=True))
    op.add_column("users", sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("review_reason", sa.String(500), nullable=True))

    # 一个账号只属一个工作区：同一账号若历史上加入了多个工作区，保留最早加入的那个。
    op.execute(
        """
        DELETE FROM workspace_members AS m
         USING workspace_members AS keep
         WHERE m.user_id = keep.user_id
           AND (m.created_at, m.workspace_id) > (keep.created_at, keep.workspace_id)
        """
    )
    op.create_unique_constraint("uq_workspace_members_user", "workspace_members", ["user_id"])
    op.execute(
        "UPDATE workspace_members SET role = 'USER' WHERE role IN ('CONTRIBUTOR', 'KNOWLEDGE_USER')"
    )
    op.drop_column("workspace_members", "can_create_kb")
    op.drop_table("kb_access")


def downgrade() -> None:
    op.create_table(
        "kb_access",
        sa.Column(
            "workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.workspace_id"), primary_key=True
        ),
        sa.Column("kb_id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.user_id"), primary_key=True),
        sa.Column("level", sa.String(16), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.add_column(
        "workspace_members",
        sa.Column("can_create_kb", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.drop_constraint("uq_workspace_members_user", "workspace_members", type_="unique")
    op.drop_column("users", "review_reason")
    op.drop_column("users", "reviewed_at")
    op.drop_column("users", "reviewed_by")
    op.drop_column("users", "status")
