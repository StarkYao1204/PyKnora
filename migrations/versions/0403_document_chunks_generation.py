"""切片按索引代次隔离。

Revision ID: 0403
Revises: 0402

document_chunks 增加 generation_id；唯一约束改为 (generation_id, version_id, chunk_no)，
重建期间新旧代次切片共存，旧引用仍能读到旧正文。数据已确认清空，不做回填。
"""

import sqlalchemy as sa
from alembic import op

revision = "0403"
down_revision = "0402"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document_chunks", sa.Column("generation_id", sa.Uuid(), nullable=False))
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
