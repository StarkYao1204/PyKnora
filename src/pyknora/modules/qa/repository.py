"""问答会话与消息的持久化操作；不在此处提交事务。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from pyknora.modules.qa.models import QaConversation, QaMessage
from pyknora.shared.web.pagination import decode_cursor, encode_cursor


def _now() -> datetime:
    return datetime.now(UTC)


def _encode_keyset(created_at: datetime, key: uuid.UUID) -> str:
    return encode_cursor(f"{created_at.isoformat()}|{key}")


def _decode_keyset(cursor: str) -> tuple[datetime, uuid.UUID]:
    raw = decode_cursor(cursor)
    dt_part, _, key_part = raw.partition("|")
    return datetime.fromisoformat(dt_part), uuid.UUID(key_part)


def title_from_question(question: str, limit: int = 30) -> str:
    """自动标题：首个问题去掉空白后截断。"""
    title = " ".join(question.split()).strip()
    return title[:limit] or "新会话"


async def create_conversation(
    db: AsyncSession, *, workspace_id: uuid.UUID, actor_id: uuid.UUID, kb_ids: list[uuid.UUID]
) -> QaConversation:
    now = _now()
    conversation = QaConversation(
        conversation_id=uuid.uuid4(),
        workspace_id=workspace_id,
        actor_id=actor_id,
        kb_ids=[str(item) for item in kb_ids],
        title=None,
        created_at=now,
        updated_at=now,
        deleted_at=None,
        message_count=0,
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
                QaConversation.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()


async def list_conversations(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    actor_id: uuid.UUID,
    limit: int = 20,
    cursor: str | None = None,
) -> tuple[list[QaConversation], str | None]:
    """按最近更新时间倒序分页；只返回本人未删除会话。"""
    query = select(QaConversation).where(
        QaConversation.workspace_id == workspace_id,
        QaConversation.actor_id == actor_id,
        QaConversation.deleted_at.is_(None),
    )
    if cursor:
        c_at, c_id = _decode_keyset(cursor)
        query = query.where(
            or_(
                QaConversation.updated_at < c_at,
                and_(QaConversation.updated_at == c_at, QaConversation.conversation_id < c_id),
            )
        )
    rows = list(
        (
            await db.execute(
                query.order_by(
                    QaConversation.updated_at.desc(), QaConversation.conversation_id.desc()
                ).limit(limit + 1)
            )
        ).scalars()
    )
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1]
        next_cursor = _encode_keyset(last.updated_at, last.conversation_id)
    return rows, next_cursor


async def rename_conversation(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    actor_id: uuid.UUID,
    conversation_id: uuid.UUID,
    title: str,
) -> QaConversation | None:
    conversation = await get_conversation(
        db,
        workspace_id=workspace_id,
        actor_id=actor_id,
        conversation_id=conversation_id,
    )
    if conversation is None:
        return None
    conversation.title = title
    conversation.updated_at = _now()
    await db.flush()
    return conversation


async def delete_conversation(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    actor_id: uuid.UUID,
    conversation_id: uuid.UUID,
) -> bool:
    """软删会话；消息保留，便于运行与审计追溯。"""
    conversation = await get_conversation(
        db,
        workspace_id=workspace_id,
        actor_id=actor_id,
        conversation_id=conversation_id,
    )
    if conversation is None:
        return False
    conversation.deleted_at = _now()
    await db.flush()
    return True


async def touch_conversation(
    db: AsyncSession,
    *,
    conversation_id: uuid.UUID,
    title: str | None = None,
    kb_ids: list[uuid.UUID] | None = None,
) -> None:
    """问答活动后刷新更新时间、消息数与（首次）标题。"""
    values: dict[str, object] = {
        "updated_at": _now(),
        "message_count": QaConversation.message_count + 2,
    }
    if title is not None:
        values["title"] = title
    if kb_ids is not None:
        values["kb_ids"] = [str(item) for item in kb_ids]
    await db.execute(
        update(QaConversation)
        .where(QaConversation.conversation_id == conversation_id)
        .values(**values)
    )


async def list_recent_messages(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    limit: int = 10,
) -> list[QaMessage]:
    """取最近 N 条消息并按时间升序返回；跳过仍在运行的空助手消息。"""
    rows = list(
        (
            await db.execute(
                select(QaMessage)
                .where(
                    QaMessage.workspace_id == workspace_id,
                    QaMessage.conversation_id == conversation_id,
                )
                .order_by(QaMessage.created_at.desc(), QaMessage.message_id.desc())
                .limit(limit)
            )
        ).scalars()
    )
    rows = [
        row
        for row in rows
        if not (row.role == "ASSISTANT" and row.status == "RUNNING" and not row.content)
    ]
    return list(reversed(rows))


async def list_messages_page(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    limit: int = 50,
    before: str | None = None,
) -> tuple[list[QaMessage], str | None, bool]:
    """最近消息分页：倒序取一页后反转为升序，游标指向更早的消息。"""
    query = select(QaMessage).where(
        QaMessage.workspace_id == workspace_id,
        QaMessage.conversation_id == conversation_id,
    )
    if before:
        b_at, b_id = _decode_keyset(before)
        query = query.where(
            or_(
                QaMessage.created_at < b_at,
                and_(QaMessage.created_at == b_at, QaMessage.message_id < b_id),
            )
        )
    rows = list(
        (
            await db.execute(
                query.order_by(QaMessage.created_at.desc(), QaMessage.message_id.desc()).limit(
                    limit + 1
                )
            )
        ).scalars()
    )
    has_more = len(rows) > limit
    if has_more:
        rows = rows[:limit]
    next_cursor = _encode_keyset(rows[-1].created_at, rows[-1].message_id) if has_more else None
    return list(reversed(rows)), next_cursor, has_more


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
    refusal_code: str | None = None,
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
        refusal_code=refusal_code,
        created_at=_now(),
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
    refusal_code: str | None = None,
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
    message.refusal_code = refusal_code
    if citations is not None:
        message.citations = citations
    await db.flush()


async def finish_if_running(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
    status: str,
    content: str | None = None,
) -> bool:
    """断连兜底：仅当助手消息仍为 RUNNING 时收敛终态，绝不覆盖已落库的结果。"""
    message = (
        await db.execute(
            select(QaMessage).where(
                QaMessage.workspace_id == workspace_id,
                QaMessage.run_id == run_id,
                QaMessage.role == "ASSISTANT",
                QaMessage.status == "RUNNING",
            )
        )
    ).scalar_one_or_none()
    if message is None:
        return False
    message.status = status
    if content:
        message.content = content
    await db.flush()
    return True


async def fail_running_messages(db: AsyncSession) -> int:
    """启动崩溃恢复：把遗留的 RUNNING 助手消息收敛为 FAILED（Q17 A）。"""
    result = await db.execute(
        update(QaMessage)
        .where(QaMessage.role == "ASSISTANT", QaMessage.status == "RUNNING")
        .values(status="FAILED")
    )
    return result.rowcount or 0


__all__ = [
    "add_message",
    "create_conversation",
    "delete_conversation",
    "fail_running_messages",
    "finish_run",
    "finish_if_running",
    "get_conversation",
    "list_conversations",
    "list_messages_page",
    "list_recent_messages",
    "message_by_run",
    "rename_conversation",
    "request_cancel",
    "title_from_question",
    "touch_conversation",
]
