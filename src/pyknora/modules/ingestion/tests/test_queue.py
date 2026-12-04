"""投递端口测试：内联队列语义、显式开关、Celery 投递成功与失败、任务名契约。"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from pyknora.contracts.enums import ActorType, JobType
from pyknora.contracts.errors import DomainError, ErrorCode
from pyknora.contracts.knowledge import JobPayloadV1
from pyknora.modules.ingestion.queue import (
    JOB_TASK_NAME,
    SWEEP_TASK_NAME,
    CeleryQueue,
    InlineQueue,
    TaskQueue,
    resolve_queue,
)
from pyknora.settings import Settings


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


class _FakeCelery:
    """记录 send_task 调用的 Celery 替身；``fail`` 时模拟 broker 不可用。"""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.sent: list[dict[str, Any]] = []

    def send_task(self, name: str, args: Any = None, task_id: str | None = None) -> None:
        if self.fail:
            raise ConnectionError("redis 连接被拒")
        self.sent.append({"name": name, "args": args, "task_id": task_id})


async def test_inline_queue_executes_immediately() -> None:
    """内联队列：投递即在当前进程执行（测试与本地开发用）。"""
    runtime = _FakeRuntime()
    queue = InlineQueue(runtime)
    payload = _payload()
    await queue.enqueue(payload)
    assert runtime.ran == [payload]


def test_inline_queue_satisfies_protocol() -> None:
    assert isinstance(InlineQueue(_FakeRuntime()), TaskQueue)


async def test_celery_queue_sends_by_task_name_with_deterministic_id() -> None:
    """投递只认任务名；任务 ID 固定为 job-{job_id}，便于按任务号检索与重试。"""
    celery = _FakeCelery()
    payload = _payload()
    await CeleryQueue(celery).enqueue(payload)
    assert celery.sent == [
        {
            "name": JOB_TASK_NAME,
            "args": [payload.model_dump(mode="json")],
            "task_id": f"job-{payload.job_id}",
        }
    ]


async def test_celery_queue_converts_broker_failure_to_retryable_503() -> None:
    """broker 任何故障都收敛成 QUEUE_UNAVAILABLE（503，可重试），不把原始异常抛给接口。"""
    with pytest.raises(DomainError) as exc_info:
        await CeleryQueue(_FakeCelery(fail=True)).enqueue(_payload())
    error = exc_info.value
    assert error.code == ErrorCode.QUEUE_UNAVAILABLE.value
    assert error.status == 503
    assert error.retryable is True


def test_queue_mode_rejects_unknown_value() -> None:
    """拼错的队列模式在配置校验阶段就失败，而不是运行时静默兜底。"""
    with pytest.raises(ValueError):
        Settings(_env_file=None, ingest_queue="Celery")


def test_resolve_queue_requires_wired_container() -> None:
    """容器没有队列时直接报错：生产上「以为异步其实同步」必须暴露出来。"""

    class _UnwiredContainer:
        ingestion = _FakeRuntime()

    with pytest.raises(RuntimeError, match="ingestion_queue"):
        resolve_queue(_UnwiredContainer())


def test_resolve_queue_prefers_container_queue() -> None:
    class _WiredContainer:
        ingestion_queue = _FakeRuntime()
        ingestion = _FakeRuntime()

    assert resolve_queue(_WiredContainer()) is _WiredContainer.ingestion_queue


def test_task_names_are_stable() -> None:
    """任务名是投递与注册两侧的唯一契约，改动会导致运行时 task not found。"""
    assert JOB_TASK_NAME == "pyknora.run_job"
    assert SWEEP_TASK_NAME == "pyknora.sweep_stuck_jobs"


def test_queue_protocol_shape() -> None:
    """协议只要求一个 enqueue，实现方无需继承。"""

    class _Custom:
        async def enqueue(self, payload: Any) -> None:
            return None

    assert isinstance(_Custom(), TaskQueue)
