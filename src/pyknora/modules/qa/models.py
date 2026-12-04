"""问答域自有表：会话、消息与流式运行状态（迁移 0312）。"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from pyknora.shared.db.base import Base


class QaConversation(Base):
    __tablename__ = "qa_conversations"
    __table_args__ = (
        Index("ix_qa_conversations_scope_created", "workspace_id", "actor_id", "created_at"),
        Index("ix_qa_conversations_scope_updated", "workspace_id", "actor_id", "updated_at"),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    actor_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    kb_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 与迁移 0312 的 TIMESTAMP WITH TIME ZONE 保持一致（asyncpg 不接受裸列收到带时区值）。
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    message_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )


class QaMessage(Base):
    __tablename__ = "qa_messages"
    __table_args__ = (
        ForeignKeyConstraint(
            ["conversation_id"],
            ["qa_conversations.conversation_id"],
            name="fk_qa_messages_conversation",
        ),
        UniqueConstraint("run_id", name="uq_qa_messages_run_id"),
        CheckConstraint("role IN ('USER', 'ASSISTANT')", name="ck_qa_messages_role"),
        CheckConstraint(
            "answer_kind IN ('ANSWER', 'REFUSAL', 'PARTIAL', 'NONE')",
            name="ck_qa_messages_answer_kind",
        ),
        Index(
            "ix_qa_messages_conversation_created",
            "workspace_id",
            "conversation_id",
            "created_at",
        ),
    )

    message_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    role: Mapped[str] = mapped_column(String(10), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    citations: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="RUNNING")
    # 回答类型：ANSWER / REFUSAL / PARTIAL / NONE。
    answer_kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default="ANSWER", server_default="ANSWER"
    )
    # 拒答原因：NO_EVIDENCE / INSUFFICIENT_EVIDENCE / CITATIONS_INVALID / NO_CITATION。
    refusal_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
