"""Persist QA conversations, messages and stream run states (0312)."""

import sqlalchemy as sa
from alembic import op

revision = "0312"
down_revision = "0311"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "qa_conversations",
        sa.Column("conversation_id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("kb_ids", sa.JSON(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_qa_conversations_scope_created",
        "qa_conversations",
        ["workspace_id", "actor_id", "created_at"],
    )
    op.create_table(
        "qa_messages",
        sa.Column("message_id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("role", sa.String(length=10), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("citations", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["qa_conversations.conversation_id"],
            name="fk_qa_messages_conversation",
        ),
        sa.UniqueConstraint("run_id", name="uq_qa_messages_run_id"),
        sa.CheckConstraint("role IN ('USER', 'ASSISTANT')", name="ck_qa_messages_role"),
    )
    op.create_index(
        "ix_qa_messages_conversation_created",
        "qa_messages",
        ["workspace_id", "conversation_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_qa_messages_conversation_created", table_name="qa_messages")
    op.drop_table("qa_messages")
    op.drop_index("ix_qa_conversations_scope_created", table_name="qa_conversations")
    op.drop_table("qa_conversations")
