"""问答消息记录回答类型（ANSWER / REFUSAL / PARTIAL / NONE）。

Revision ID: 0328
Revises: 0327

门控拒答与引用全失效拒答需要和历史回答区分；存量记录按 ANSWER 回填。
"""

import sqlalchemy as sa
from alembic import op

revision = "0328"
down_revision = "0327"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "qa_messages",
        sa.Column("answer_kind", sa.String(length=16), nullable=False, server_default="ANSWER"),
    )
    op.create_check_constraint(
        "ck_qa_messages_answer_kind",
        "qa_messages",
        "answer_kind IN ('ANSWER', 'REFUSAL', 'PARTIAL', 'NONE')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_qa_messages_answer_kind", "qa_messages", type_="check")
    op.drop_column("qa_messages", "answer_kind")
