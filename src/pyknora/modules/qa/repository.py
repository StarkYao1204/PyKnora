"""问答会话与消息的持久化操作；不在此处提交事务。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from pyknora.modules.qa.models import QaConversation, QaMessage


async def create_conversation(
    db: AsyncSession, *, workspace_id: uuid.UUID, actor_id: uuid.UUID, kb_ids: list[uuid.UUID]
) -> QaConversation:
    conversation = QaConversation(
        conversation_id=uuid.uuid4(),
        workspace_id=workspace_id,
        actor_id=actor_id,
        kb_ids=[str(item) for item in kb_ids],
        created_at=datetime.now(UTC),
    )
    db.add(conversation)
    await db.flush()
    return conversation


async def get_conversation(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    actor_id: uuid.UUID,
    conversation_id: uuid.UUID,
) -> QaConversation | None:
    return (
        await db.execute(
            select(QaConversation).where(
                QaConversation.conversation_id == conversation_id,
                QaConversation.workspace_id == workspace_id,
                QaConversation.actor_id == actor_id,
            )
        )
    ).scalar_one_or_none()


async def list_messages(
    db: AsyncSession, *, workspace_id: uuid.UUID, conversation_id: uuid.UUID, limit: int = 50
) -> list[QaMessage]:
    result = await db.execute(
        select(QaMessage)
        .where(
            QaMessage.workspace_id == workspace_id,
            QaMessage.conversation_id == conversation_id,
        )
        .order_by(QaMessage.created_at.asc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def add_message(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    role: str,
    content: str,
    run_id: uuid.UUID | None = None,
    citations: list | None = None,
    status: str = "COMPLETED",
    answer_kind: str = "ANSWER",
) -> QaMessage:
    message = QaMessage(
        message_id=uuid.uuid4(),
        workspace_id=workspace_id,
        conversation_id=conversation_id,
        run_id=run_id,
        role=role,
        content=content,
        citations=citations or [],
        status=status,
        answer_kind=answer_kind,
        created_at=datetime.now(UTC),
    )
    db.add(message)
    await db.flush()
    return message


async def message_by_run(
    db: AsyncSession, *, workspace_id: uuid.UUID, actor_id: uuid.UUID, run_id: uuid.UUID
) -> QaMessage | None:
    result = await db.execute(
        select(QaMessage)
        .join(QaConversation, QaMessage.conversation_id == QaConversation.conversation_id)
        .where(
            QaMessage.workspace_id == workspace_id,
            QaMessage.run_id == run_id,
            QaMessage.role == "ASSISTANT",
            QaConversation.actor_id == actor_id,
        )
    )
    return result.scalar_one_or_none()


async def request_cancel(db: AsyncSession, *, workspace_id: uuid.UUID, run_id: uuid.UUID) -> bool:
    message = (
        await db.execute(
            select(QaMessage).where(
                QaMessage.workspace_id == workspace_id, QaMessage.run_id == run_id
            )
        )
    ).scalar_one_or_none()
    if message is None or message.status != "RUNNING":
        return False
    message.cancel_requested = True
    await db.flush()
    return True


async def finish_run(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
    status: str,
    content: str,
    citations: list | None = None,
    answer_kind: str | None = None,
) -> None:
    message = (
        await db.execute(
            select(QaMessage).where(
                QaMessage.workspace_id == workspace_id,
                QaMessage.run_id == run_id,
                QaMessage.role == "ASSISTANT",
            )
        )
    ).scalar_one_or_none()
    if message is None:
        return
    message.status = status
    message.content = content
    if answer_kind is not None:
        message.answer_kind = answer_kind
    if citations is not None:
        message.citations = citations
    await db.flush()


async def fail_running_messages(db: AsyncSession) -> int:
    """启动崩溃恢复：把遗留的 RUNNING 助手消息收敛为 FAILED（Q17 A）。"""
    result = await db.execute(
        update(QaMessage)
        .where(QaMessage.role == "ASSISTANT", QaMessage.status == "RUNNING")
        .values(status="FAILED")
    )
    return result.rowcount or 0
