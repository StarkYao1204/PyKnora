"""投递端口测试：内联队列语义、容器兜底解析、DSN 前缀剥离。"""

from __future__ import annotations

import uuid
from typing import Any

from pyknora.contracts.enums import ActorType, JobType
from pyknora.contracts.knowledge import JobPayloadV1
from pyknora.modules.ingestion.queue import (
    INGEST_TASK_NAME,
    InlineQueue,
    TaskQueue,
    psycopg_conninfo,
    resolve_queue,
)


def _payload() -> JobPayloadV1:
    return JobPayloadV1(
        job_id=uuid.uuid4(),
        job_type=JobType.INGEST_FILE,
        workspace_id=uuid.uuid4(),
        kb_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        version_id=uuid.uuid4(),
        target_id=uuid.uuid4(),
        expected_attempt_no=1,
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=uuid.uuid4(),
    )


class _FakeRuntime:
    """记录 run 调用，代替真实的 IngestionRuntime（不连库、不跑流水线）。"""

    def __init__(self) -> None:
        self.ran: list[JobPayloadV1] = []

    async def run(self, payload: JobPayloadV1) -> str:
        self.ran.append(payload)
        return "done"


async def test_inline_queue_executes_immediately() -> None:
    """内联队列：投递即在当前进程执行，行为与改造前的同步调用一致。"""
    runtime = _FakeRuntime()
    queue = InlineQueue(runtime)
    payload = _payload()
    await queue.enqueue(payload)
    assert runtime.ran == [payload]


def test_inline_queue_satisfies_protocol() -> None:
    assert isinstance(InlineQueue(_FakeRuntime()), TaskQueue)


def test_resolve_queue_falls_back_when_container_unwired() -> None:
    """容器没接 ingestion_queue 时退回内联执行。

    这是"不依赖组员"的关键：A 的改动能在 container.py 接线前独立运行。
    """

    class _UnwiredContainer:
        ingestion = _FakeRuntime()

    queue = resolve_queue(_UnwiredContainer())
    assert isinstance(queue, InlineQueue)


def test_resolve_queue_prefers_container_queue() -> None:
    """组长接线后，容器里的队列优先（不会被内联实现顶掉）。"""

    class _WiredContainer:
        ingestion_queue = _FakeRuntime()
        ingestion = _FakeRuntime()

    queue = resolve_queue(_WiredContainer())
    assert queue is _WiredContainer.ingestion_queue


def test_psycopg_conninfo_strips_asyncpg_dialect() -> None:
    """SQLAlchemy 的 +asyncpg 方言标记必须剥掉，否则 psycopg 报非法连接参数。"""
    dsn = "postgresql+asyncpg://pyknora:pyknora@localhost:5432/pyknora"
    assert psycopg_conninfo(dsn) == "postgresql://pyknora:pyknora@localhost:5432/pyknora"
    # 已经是 psycopg 格式时保持原样。
    plain = "postgresql://user:pwd@db:5432/app"
    assert psycopg_conninfo(plain) == plain


def test_ingest_task_name_is_stable() -> None:
    """任务名是投递与注册两侧的唯一契约，改动会导致运行时 task not found。"""
    assert INGEST_TASK_NAME == "pyknora.ingest_file"


def test_queue_protocol_shape() -> None:
    """协议只要求一个 enqueue，实现方无需继承。"""

    class _Custom:
        async def enqueue(self, payload: Any) -> None:
            return None

    assert isinstance(_Custom(), TaskQueue)
