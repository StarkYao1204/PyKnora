"""常驻 Worker 进程入口：Procrastinate 队列消费。

**为什么单独一个文件，而不是写进 ``worker/app.py``：**
``modules/ingestion/assembly.py`` 会 import ``worker.app`` 的 ``collect_handlers``
（任务自动发现）。若 ``worker/app.py`` 里出现 ``import pyknora.app.ingest_runtime``，
就形成「modules → worker → app」的跨层链路，``lint-imports`` 的分层契约会直接报错。
把消费入口放到本文件后：没有任何业务模块 import 它，越层链路自然消失。

进程启动方式（由部署侧决定，本文件不写 ``__main__``，避免私自改共享文件）：

    python -c "import asyncio, ...; asyncio.run(run_worker(settings, session_factory, key))"

前置条件：目标库必须已建 Procrastinate 自己的表，否则 defer 时会报
``relation "procrastinate_jobs" does not exist``：

    uv run --frozen procrastinate schema --apply --conninfo "postgresql://..."
"""

from __future__ import annotations

from typing import Any


def build_queue_app(settings: Any, session_factory: Any, master_key: bytes) -> Any:
    """构造 Procrastinate App，并把入库任务注册进去。

    惰性 import 的原因：``procrastinate`` / ``psycopg`` 会把连接池一起拉进来，
    放模块顶层会让所有 import 本模块的进程都付出这份开销。
    """
    try:
        from procrastinate import App, PsycopgConnector
    except ImportError as exc:
        raise RuntimeError(
            "启动 Worker 失败：缺少依赖 procrastinate / psycopg（ImportError）。"
            "请确认已执行 uv sync（两者已在 uv.lock 中锁定）"
        ) from exc

    from pyknora.app.ingest_runtime import IngestionRuntime
    from pyknora.contracts.knowledge import JobPayloadV1
    from pyknora.modules.ingestion.queue import INGEST_TASK_NAME, psycopg_conninfo

    runtime = IngestionRuntime(session_factory, master_key, settings=settings)
    queue_app = App(connector=PsycopgConnector(conninfo=psycopg_conninfo(settings.database_url)))

    @queue_app.task(name=INGEST_TASK_NAME)
    async def _ingest_file(payload: dict) -> None:
        """消费一次入库任务：校验载荷后跑完整流水线。

        业务失败已在流水线内部收敛成 FAILED 状态并写库；这里抛出的都是基础设施级
        错误（载荷非法、连接断开），交给 Procrastinate 记成 failed 并按重试策略处理。
        """
        try:
            job_payload = JobPayloadV1.model_validate(payload)
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(
                f"入库任务载荷非法：JobPayloadV1 校验失败（{type(exc).__name__}：{exc}）"
            ) from exc
        await runtime.run(job_payload)

    return queue_app


async def run_worker(settings: Any, session_factory: Any, master_key: bytes) -> None:
    """常驻消费循环；由外部入口（docker command 或 ``python -m``）调用。"""
    queue_app = build_queue_app(settings, session_factory, master_key)
    async with queue_app.open_async():
        try:
            await queue_app.run_worker_async()
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(
                f"Worker 消费循环异常退出（{type(exc).__name__}：{exc}）。"
                "常见原因：PostgreSQL 未启动，或未执行 procrastinate schema --apply 建表"
            ) from exc
