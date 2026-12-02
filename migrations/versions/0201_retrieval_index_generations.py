"""Create index generations with one active generation per knowledge base."""

import sqlalchemy as sa
from alembic import op

revision = "0201"
down_revision = "0200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "index_generations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("kb_id", sa.Uuid(), nullable=False),
        sa.Column("config_fingerprint", sa.JSON(), nullable=False),
        sa.Column("fingerprint_sha256", sa.String(64), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "BUILDING",
                "ACTIVE",
                "FAILED",
                "RETIRED",
                name="index_generation_status",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("workspace_id", "kb_id", "id", name="uq_index_generations_scope_id"),
    )
    op.create_index(
        "uq_index_generations_active_per_kb",
        "index_generations",
        ["workspace_id", "kb_id"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
        sqlite_where=sa.text("status = 'ACTIVE'"),
    )
    op.add_column("search_entries", sa.Column("entry_id", sa.BigInteger(), sa.Identity()))
    op.add_column("search_entries", sa.Column("generation_id", sa.Uuid(), nullable=True))
    op.drop_constraint("search_entries_pkey", "search_entries", type_="primary")
    op.create_primary_key("pk_search_entries", "search_entries", ["entry_id"])
    op.create_foreign_key(
        "fk_search_entries_generation_scope",
        "search_entries",
        "index_generations",
        ["workspace_id", "kb_id", "generation_id"],
        ["workspace_id", "kb_id", "id"],
    )
    op.create_unique_constraint(
        "uq_search_entries_generation_chunk",
        "search_entries",
        ["generation_id", "version_id", "chunk_id"],
    )
    # 旧索引缺少配置指纹，等待 G1 领用时继续保留原有的重试去重规则。
    op.create_index(
        "uq_search_entries_legacy_chunk",
        "search_entries",
        ["workspace_id", "version_id", "chunk_id", "embedding_config_id"],
        unique=True,
        postgresql_where=sa.text("generation_id IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_search_entries_legacy_chunk", table_name="search_entries")
    op.drop_constraint("uq_search_entries_generation_chunk", "search_entries", type_="unique")
    op.drop_constraint("fk_search_entries_generation_scope", "search_entries", type_="foreignkey")
    op.drop_constraint("pk_search_entries", "search_entries", type_="primary")
    op.create_primary_key(
        "search_entries_pkey",
        "search_entries",
        ["workspace_id", "version_id", "chunk_id", "embedding_config_id"],
    )
    op.drop_column("search_entries", "generation_id")
    op.drop_column("search_entries", "entry_id")
    op.drop_index("uq_index_generations_active_per_kb", table_name="index_generations")
    op.drop_table("index_generations")
