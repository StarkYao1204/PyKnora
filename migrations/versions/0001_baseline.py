"""A-01 基线迁移（号段 0001-0099）。

阶段 1 空库基线：本迁移不建业务表，业务表由 A-02 起的各域任务在各自号段提交。
保留空迁移是为了确认 Alembic 链路可用、版本号连续。
"""

from __future__ import annotations

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
