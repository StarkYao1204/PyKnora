"""切片按索引代次隔离。

Revision ID: 0403
Revises: 0402

document_chunks 增加 generation_id；唯一约束改为 (generation_id, version_id, chunk_no)，
重建期间新旧代次切片共存，旧引用仍能读到旧正文。

generation_id 按「先加可空列 → 回填 → 再置非空」三步完成：直接加非空列在表里已有数据时
会失败，中断后续迁移。存量切片归入所在知识库最早的那个代次（没有代次的归入一个占位代次），
回填后再收紧约束。
"""

import sqlalchemy as sa
from alembic import op

revision = "0403"
down_revision = "0402"
branch_labels = None
depends_on = None

# 存量切片没有任何代次可归属时使用的占位代次（全局固定值，可重复执行）。
_PLACEHOLDER_GENERATION = "00000000-0000-4000-8000-000000000403"


def upgrade() -> None:
    op.add_column("document_chunks", sa.Column("generation_id", sa.Uuid(), nullable=True))
    # 每个知识库最早的代次 = 最早的切片当时写入的代次；没有代次的知识库用占位代次。
    op.execute(
        f"""
        UPDATE document_chunks AS c
           SET generation_id = COALESCE(
               (
                   SELECT g.id
                     FROM index_generations AS g
                    WHERE g.workspace_id = c.workspace_id AND g.kb_id = c.kb_id
                    ORDER BY g.created_at ASC
                    LIMIT 1
               ),
               '{_PLACEHOLDER_GENERATION}'::uuid
           )
         WHERE c.generation_id IS NULL
        """
    )
    op.alter_column("document_chunks", "generation_id", nullable=False)
    op.drop_constraint("uq_document_chunks_version_no", "document_chunks", type_="unique")
    op.create_unique_constraint(
        "uq_document_chunks_generation_no",
        "document_chunks",
        ["generation_id", "version_id", "chunk_no"],
    )
    op.create_index(
        "ix_document_chunks_generation_version",
        "document_chunks",
        ["generation_id", "version_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_document_chunks_generation_version", table_name="document_chunks")
    op.drop_constraint("uq_document_chunks_generation_no", "document_chunks", type_="unique")
    op.create_unique_constraint(
        "uq_document_chunks_version_no", "document_chunks", ["version_id", "chunk_no"]
    )
    op.drop_column("document_chunks", "generation_id")
