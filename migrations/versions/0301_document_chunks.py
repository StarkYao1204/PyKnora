"""Create the per-chunk body table used by citation excerpts.

成员 A 的迁移（号段 0301~0309）。前链为本仓当前 head ``0312``（B 的问答会话表），
挂到最新 head 而不是原始的 0203，是为了让 ``alembic heads`` 保持单头 —— 手册要求
提 PR 前必须单头。若后续 C 也新增迁移，由组长合入时统一串链。

本表替代 ``ContentReaderAdapter`` 早先"返回整篇原文"的占位实现：引用时按
``chunk_id`` 精确取回该切片正文与其 locator（页码 / 行号 / 章节路径）。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0301"
down_revision = "0312"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "document_chunks",
        sa.Column("chunk_id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("kb_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("chunk_no", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("locator", sa.JSON(), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        # 同版本内切片序号唯一：重投同一版本时先删后插，这条约束是并发下的最后防线。
        sa.UniqueConstraint("version_id", "chunk_no", name="uq_document_chunks_version_no"),
    )
    # 引用读取按 version_id 批量取，单值索引足够；不为 workspace_id 单独建索引，
    # 因为所有查询都同时带 version_id，组合索引的收益不抵写入成本。
    op.create_index("ix_document_chunks_version", "document_chunks", ["version_id"])


def downgrade() -> None:
    op.drop_index("ix_document_chunks_version", table_name="document_chunks")
    op.drop_table("document_chunks")
