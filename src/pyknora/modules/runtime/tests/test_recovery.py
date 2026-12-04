"""崩溃恢复：启动时把遗留 RUNNING 收敛为 FAILED（Q17 A）。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pyknora.contracts.enums import RunKind, RunStatus
from pyknora.modules.qa.models import QaMessage
from pyknora.modules.qa.repository import fail_running_messages
from pyknora.modules.runtime.models import Run
from pyknora.modules.runtime.service import RuntimeControlService


async def test_recover_stale_runs_marks_running_as_failed() -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(Run.__table__.create)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    stale = Run(
        run_id=uuid.uuid4(),
        request_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        kind=RunKind.CHAT.value,
        status=RunStatus.RUNNING.value,
        actor_id=uuid.uuid4(),
        actor_type="USER",
        started_at=datetime.now(UTC),
    )
    async with session_factory() as db:
        db.add(stale)
        await db.commit()

    count = await RuntimeControlService(session_factory).recover_stale_runs()

    async with session_factory() as db:
        row = await db.get(Run, stale.run_id)
        assert count == 1
        assert row.status == RunStatus.FAILED.value
        assert row.finished_at is not None
        assert row.failure["code"] == "CRASHED"
    await engine.dispose()


async def test_fail_running_messages_only_touches_assistant_running() -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(QaMessage.__table__.create)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(UTC)
    running = QaMessage(
        message_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        role="ASSISTANT",
        content="",
        citations=[],
        status="RUNNING",
        answer_kind="NONE",
        created_at=now,
    )
    completed = QaMessage(
        message_id=uuid.uuid4(),
        workspace_id=running.workspace_id,
        conversation_id=running.conversation_id,
        role="ASSISTANT",
        content="答",
        citations=[],
        status="COMPLETED",
        answer_kind="ANSWER",
        created_at=now,
    )
    async with session_factory() as db:
        db.add_all([running, completed])
        await db.commit()

    async with session_factory() as db:
        count = await fail_running_messages(db)
        await db.commit()

    async with session_factory() as db:
        assert count == 1
        assert (await db.get(QaMessage, running.message_id)).status == "FAILED"
        assert (await db.get(QaMessage, completed.message_id)).status == "COMPLETED"
    await engine.dispose()
