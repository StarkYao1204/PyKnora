"""入库任务的重试与巡检字段。

Revision ID: 0323
Revises: 0322

- ingest_jobs：终态时间、下次重试时间、最近错误类别、已用掉的自动重试次数
- job_attempts：本次尝试失败的类别
"""

import sqlalchemy as sa
from alembic import op

revision = "0323"
down_revision = "0322"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ingest_jobs",
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "ingest_jobs",
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "ingest_jobs",
        sa.Column("last_error_class", sa.String(32), nullable=True),
    )
    op.add_column(
        "ingest_jobs",
        sa.Column("auto_retries", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "job_attempts",
        sa.Column("error_class", sa.String(32), nullable=True),
    )
    # 巡检按「非终态 + 更新时间」扫描。
    op.create_index("ix_ingest_jobs_status_updated", "ingest_jobs", ["status", "updated_at"])


def downgrade() -> None:
    op.drop_index("ix_ingest_jobs_status_updated", table_name="ingest_jobs")
    op.drop_column("job_attempts", "error_class")
    op.drop_column("ingest_jobs", "auto_retries")
    op.drop_column("ingest_jobs", "last_error_class")
    op.drop_column("ingest_jobs", "next_retry_at")
    op.drop_column("ingest_jobs", "finished_at")
