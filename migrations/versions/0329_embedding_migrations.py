"""换 Embedding 配置的索引迁移计划与进度（D8）。

Revision ID: 0329
Revises: 0328

规划号、候选代次、任务号与按文档计数；RUNNING 时每库唯一，防止并发迁移。
"""

import sqlalchemy as sa
from alembic import op

revision = "0329"
down_revision = "0328"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "embedding_migrations",
        sa.Column("plan_id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("kb_id", sa.Uuid(), nullable=False),
        sa.Column("from_generation_id", sa.Uuid(), nullable=False),
        sa.Column("to_generation_id", sa.Uuid(), nullable=False),
        sa.Column("from_config_id", sa.Uuid(), nullable=False),
        sa.Column("to_config_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("snapshot_sha256", sa.String(length=64), nullable=False),
        sa.Column("total_documents", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("processed_documents", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed_documents", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('RUNNING', 'READY', 'FAILED')", name="ck_embedding_migrations_status"
        ),
    )
    op.create_index(
        "uq_embedding_migrations_running_per_kb",
        "embedding_migrations",
        ["workspace_id", "kb_id"],
        unique=True,
        postgresql_where=sa.text("status = 'RUNNING'"),
    )
    op.create_index(
        "ix_embedding_migrations_scope_created",
        "embedding_migrations",
        ["workspace_id", "kb_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_embedding_migrations_scope_created", table_name="embedding_migrations")
    op.drop_index("uq_embedding_migrations_running_per_kb", table_name="embedding_migrations")
    op.drop_table("embedding_migrations")
