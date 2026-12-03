"""入库任务投递端口：生产走 Procrastinate，开发/测试走进程内直跑。

为什么要抽这一层：
1. ``pytest -q`` 不允许依赖 PostgreSQL。用 ``InlineQueue`` 时投递即在当前事件循环里
   执行完，sqlite 内存库也能跑通整条链路。
2. 组长在 ``container.py`` 接线时只需塞一个 ``ingestion_queue`` 字段，本模块的 api.py
   无需改动 —— 取不到字段时 ``resolve_queue`` 自动退回内联执行，master 不会因此变红。
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from pyknora.contracts.knowledge import JobPayloadV1

# 任务名必须与 worker/app.py 注册时使用的名字逐字一致。分开写两处会导致
# defer 时报「task not found」，而这类错误只在运行时暴露，静态检查抓不到。
INGEST_TASK_NAME = "pyknora.ingest_file"


@runtime_checkable
class TaskQueue(Protocol):
    """投递端口：只负责把载荷交给执行侧，不关心执行方是同进程还是独立 Worker。"""

    def enqueue(self, payload: JobPayloadV1) -> Any: ...


class InlineQueue:
    """开发/测试实现：投递即在当前进程内执行，不连队列、不起 Worker。

    语义上仍是"异步"的（接口先返回 202），只是执行方与 API 同进程。
    这让改造前后的行为完全一致，所有既有测试无需改动。
    """

    def __init__(self, runtime: Any) -> None:
        self._runtime = runtime

    async def enqueue(self, payload: JobPayloadV1) -> None:
        await self._runtime.run(payload)


class ProcrastinateQueue:
    """生产实现：把载荷写进 ``procrastinate_jobs`` 表，由常驻 Worker 领取。"""

    def __init__(self, app: Any) -> None:
        self._app = app

    async def enqueue(self, payload: JobPayloadV1) -> None:
        # open_async 是 procrastinate 3.x 的连接生命周期入口；每次 defer 单独开关
        # 会多一次连接池握手（本地 PG 约 1ms），属于可接受开销，先不做池化复用。
        async with self._app.open_async():
            await self._app.configure_task(INGEST_TASK_NAME).defer_async(
                payload=payload.model_dump(mode="json")
            )


def psycopg_conninfo(database_url: str) -> str:
    """把 SQLAlchemy 的 DSN 转成 psycopg 能直接吃的形式。

    ``postgresql+asyncpg://`` 里的 ``+asyncpg`` 是 SQLAlchemy 的方言标记，
    psycopg 不认识；直接传会报「invalid connection option "asyncpg"」。

    只替换一次（count=1），避免 DSN 里的用户名或密码恰好包含该片段时被误改。
    """
    return database_url.replace("postgresql+asyncpg://", "postgresql://", 1)


def resolve_queue(container: Any) -> TaskQueue:
    """从容器取队列；容器未接线时退回内联执行。

    这是本模块"不依赖组员"的关键：A 的改动可以在 ``container.py`` 还没接线时
    独立运行与测试；组长合入时补一个 ``ingestion_queue`` 字段即可切到真实队列，
    api.py 一行都不用改。
    """
    queue = getattr(container, "ingestion_queue", None)
    if queue is not None:
        return queue
    return InlineQueue(container.ingestion)
