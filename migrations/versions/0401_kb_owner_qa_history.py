"""个人知识库归属、问答会话历史字段与拒答原因。

Revision ID: 0401
Revises: 0329

- knowledge_bases 增加 owner_user_id；每用户一个个人知识库；
  名称不再要求全工作区唯一，改为 (workspace_id, owner_user_id) 未删除行唯一。
- qa_conversations 增加 updated_at / deleted_at / message_count，用于列表排序与软删。
- qa_messages 增加 refusal_code，用于落库拒答原因。
"""

import sqlalchemy as sa
from alembic import op

revision = "0401"
down_revision = "0329"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("knowledge_bases", sa.Column("owner_user_id", sa.Uuid(), nullable=True))
    op.drop_constraint("uq_kb_workspace_name", "knowledge_bases", type_="unique")
    op.create_index(
        "uq_knowledge_bases_owner_active",
        "knowledge_bases",
        ["workspace_id", "owner_user_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL AND owner_user_id IS NOT NULL"),
        sqlite_where=sa.text("deleted_at IS NULL AND owner_user_id IS NOT NULL"),
    )
    op.create_index("ix_knowledge_bases_workspace", "knowledge_bases", ["workspace_id"])

    op.add_column(
        "qa_conversations", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.execute("UPDATE qa_conversations SET updated_at = created_at WHERE updated_at IS NULL")
    op.alter_column("qa_conversations", "updated_at", nullable=False)
    op.add_column(
        "qa_conversations", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "qa_conversations",
        sa.Column("message_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index(
        "ix_qa_conversations_scope_updated",
        "qa_conversations",
        ["workspace_id", "actor_id", "updated_at"],
    )

    op.add_column("qa_messages", sa.Column("refusal_code", sa.String(length=32), nullable=True))


def downgrade() -> None:
    op.drop_column("qa_messages", "refusal_code")
    op.drop_index("ix_qa_conversations_scope_updated", table_name="qa_conversations")
    op.drop_column("qa_conversations", "message_count")
    op.drop_column("qa_conversations", "deleted_at")
    op.drop_column("qa_conversations", "updated_at")
    op.drop_index("ix_knowledge_bases_workspace", table_name="knowledge_bases")
    op.drop_index("uq_knowledge_bases_owner_active", table_name="knowledge_bases")
    op.create_unique_constraint("uq_kb_workspace_name", "knowledge_bases", ["workspace_id", "name"])
    op.drop_column("knowledge_bases", "owner_user_id")
