"""文档归属与并发约束。

Revision ID: 0325
Revises: 0324

- documents：新增归属人 owner_user_id，存量按来源记录的导入人回填；
  同库、同归属人、同文件名的未删除文档唯一
- document_versions：同文档版本号唯一（此前只在服务层先查后插，并发会重复）
"""

import sqlalchemy as sa
from alembic import op

revision = "0325"
down_revision = "0324"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("owner_user_id", sa.Uuid(), nullable=True))
    # 每个文档取最早的一条来源记录的导入人作为归属人；没有来源记录的保持为空（只对管理员可见）。
    op.execute(
        """
        UPDATE documents AS d
           SET owner_user_id = (
               SELECT s.imported_by FROM sources AS s
                WHERE s.document_id = d.document_id
                ORDER BY s.imported_at ASC, s.source_id ASC
                LIMIT 1
           )
         WHERE d.owner_user_id IS NULL
        """
    )
    op.create_index(
        "uq_documents_owner_title_active",
        "documents",
        ["kb_id", "owner_user_id", "title"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL AND owner_user_id IS NOT NULL"),
        sqlite_where=sa.text("deleted_at IS NULL AND owner_user_id IS NOT NULL"),
    )
    op.create_unique_constraint(
        "uq_document_versions_no", "document_versions", ["document_id", "version_no"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_document_versions_no", "document_versions", type_="unique")
    op.drop_index("uq_documents_owner_title_active", table_name="documents")
    op.drop_column("documents", "owner_user_id")
