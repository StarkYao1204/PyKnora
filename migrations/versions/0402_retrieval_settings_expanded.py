"""工作区检索参数扩展：查询期参数与索引期参数。

Revision ID: 0402
Revises: 0401

查询期参数保存即生效；索引期参数（index_* / embedding_config_id）需要重建后生效。
"""

import sqlalchemy as sa
from alembic import op

revision = "0402"
down_revision = "0401"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "retrieval_settings",
        sa.Column("candidate_pool", sa.Integer(), nullable=False, server_default="30"),
    )
    op.add_column(
        "retrieval_settings", sa.Column("rrf_k", sa.Integer(), nullable=False, server_default="60")
    )
    op.add_column(
        "retrieval_settings",
        sa.Column("vector_weight", sa.Float(), nullable=False, server_default="1"),
    )
    op.add_column(
        "retrieval_settings",
        sa.Column("keyword_weight", sa.Float(), nullable=False, server_default="1"),
    )
    op.add_column(
        "retrieval_settings",
        sa.Column("rerank_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "retrieval_settings",
        sa.Column("rerank_top_n", sa.Integer(), nullable=False, server_default="20"),
    )
    op.add_column(
        "retrieval_settings",
        sa.Column("rerank_relative_floor", sa.Float(), nullable=False, server_default="0"),
    )
    op.add_column(
        "retrieval_settings",
        sa.Column("default_mode", sa.String(length=16), nullable=False, server_default="hybrid"),
    )
    op.add_column(
        "retrieval_settings",
        sa.Column("query_rewrite_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "retrieval_settings",
        sa.Column("index_chunk_size", sa.Integer(), nullable=False, server_default="400"),
    )
    op.add_column(
        "retrieval_settings",
        sa.Column("index_chunk_overlap", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "retrieval_settings",
        sa.Column("index_max_chars", sa.Integer(), nullable=False, server_default="800"),
    )
    op.add_column(
        "retrieval_settings",
        sa.Column(
            "preprocessing_version", sa.String(length=32), nullable=False, server_default="v1"
        ),
    )
    op.add_column("retrieval_settings", sa.Column("embedding_config_id", sa.Uuid(), nullable=True))
    op.add_column("retrieval_settings", sa.Column("updated_by", sa.Uuid(), nullable=True))


def downgrade() -> None:
    for column in (
        "updated_by",
        "embedding_config_id",
        "preprocessing_version",
        "index_max_chars",
        "index_chunk_overlap",
        "index_chunk_size",
        "query_rewrite_enabled",
        "default_mode",
        "rerank_relative_floor",
        "rerank_top_n",
        "rerank_enabled",
        "keyword_weight",
        "vector_weight",
        "rrf_k",
        "candidate_pool",
    ):
        op.drop_column("retrieval_settings", column)
