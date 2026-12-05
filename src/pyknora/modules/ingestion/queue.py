"""任务投递端口：生产走 Celery + Redis，开发 / 测试走进程内直跑。

为什么要抽这一层：
1. ``pytest -q`` 不允许依赖 Redis。用 ``InlineQueue`` 时投递即在当前事件循环里
   执行完，sqlite 内存库也能跑通整条链路。
2. 队列模式是**显式配置**（``INGEST_QUEUE``）：容器没有队列时直接报错，不再静默
   退回内联——生产上「以为异步、其实同步」比「启动即失败」更难被发现。
"""

from __future__ import annotations

import asyncio
from typing import Any, Protocol, runtime_checkable

from pyknora.contracts.errors import DomainError, ErrorCode
from pyknora.contracts.knowledge import JobPayloadV1

# 任务名是跨进程契约：API 进程 send_task 与 Worker 进程注册任务必须逐字一致。
# 装配层（app/celery_tasks.py）从这里 import，避免两处各写一份。
JOB_TASK_NAME = "pyknora.run_job"
SWEEP_TASK_NAME = "pyknora.sweep_stuck_jobs"

# 投递等待上限：broker 不可用时不能把事件循环卡住。
_ENQUEUE_TIMEOUT_SECONDS = 10.0


@runtime_checkable
class TaskQueue(Protocol):
    """投递端口：只负责把载荷交给执行侧，不关心执行方是同进程还是独立 Worker。"""

    def enqueue(self, payload: JobPayloadV1) -> Any: ...


class InlineQueue:
    """开发 / 测试实现：投递即在当前进程内执行，不连队列、不起 Worker。"""

    def __init__(self, runtime: Any) -> None:
        self._runtime = runtime

    async def enqueue(self, payload: JobPayloadV1) -> None:
        try:
            await self._runtime.run(payload)
        except DomainError:
            raise
        except Exception as exc:  # noqa: BLE001 - 与 CeleryQueue 同口径：任何执行故障都收敛成可重试错误
            # 进程内执行同样是「投递」的一部分。不收敛的话调用方拿到的是裸异常（500），
            # 而任务与版本已经落库却没人推进，永远停在「排队中」。
            raise DomainError(
                ErrorCode.QUEUE_UNAVAILABLE,
                "任务在进程内执行失败，请稍后重试。",
                retryable=True,
            ) from exc


class CeleryQueue:
    """生产实现：把载荷交给 Celery（Redis broker），由常驻 Worker 领取。

    只用 ``send_task``（按任务名投递），API 进程不需要注册任务实现。
    任务 ID 固定为 ``job-{job_id}``：Worker 日志可按任务号检索，重试沿用同一个 ID。
    """

    def __init__(self, celery_app: Any) -> None:
        self._app = celery_app

    async def enqueue(self, payload: JobPayloadV1) -> None:
        try:
            # send_task 是同步的 Redis 往返，放进线程里做，不阻塞事件循环。
            await asyncio.wait_for(
                asyncio.to_thread(
                    self._app.send_task,
                    JOB_TASK_NAME,
                    args=[payload.model_dump(mode="json")],
                    task_id=f"job-{payload.job_id}",
                ),
                timeout=_ENQUEUE_TIMEOUT_SECONDS,
            )
        except Exception as exc:  # noqa: BLE001 - broker 的任何故障都收敛成同一个可重试错误
            raise DomainError(
                ErrorCode.QUEUE_UNAVAILABLE,
                "任务队列暂不可用，请稍后重试。",
                retryable=True,
            ) from exc


def resolve_queue(container: Any) -> TaskQueue:
    """取容器的队列；容器没有接线时直接报错，不退回内联执行。"""
    queue = getattr(container, "ingestion_queue", None)
    if queue is None:
        raise RuntimeError(
            "容器没有 ingestion_queue：请在装配层用 build_queue 接入队列"
            "（INGEST_QUEUE=celery 或 inline）。"
        )
    return queue
