"""业务任务的执行入口（装配层）：按任务类型分发到各运行时。

这里是**唯一**允许同时 import 多个业务模块实现的地方（与 ``ingest_runtime`` 同级）。
Celery 任务函数（``celery_tasks.py``）只做「同步壳 → 异步体」的转接，业务分发都在这里。

Worker 进程不在启动时连数据库：每执行一个任务才构建一次装配容器，结束即释放连接。
原因是任务体是异步的，每次执行用新的事件循环，连接不能跨循环复用。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta

from pyknora.app.container import Container, build_container
from pyknora.contracts.enums import JobStatus, JobType
from pyknora.contracts.knowledge import JobPayloadV1
from pyknora.settings import Settings, get_settings


@dataclass(frozen=True)
class JobExecution:
    """一次执行的结论，供 Celery 任务决定确认、重试还是放弃。"""

    status: JobStatus
    reason: str | None = None
    # True 表示业务表已把任务排回队列；投递方应携带 next_payload 退避后重新投递。
    retry_scheduled: bool = False
    next_payload: dict | None = None
    # 重新投递前应等待的秒数。
    countdown: int = 0


class UnknownJobError(RuntimeError):
    """载荷非法或任务类型没有执行器（部署版本不一致、注册遗漏）。"""


async def _run_through_ingestion(container: Container, job: JobPayloadV1) -> JobExecution:
    """入库与清理都经 ingestion 运行时分发到已注册的处理器。"""
    outcome = await container.ingestion.run(job)
    return JobExecution(
        status=outcome.status,
        reason=outcome.reason,
        retry_scheduled=outcome.retry_scheduled,
        next_payload=(
            outcome.next_payload.model_dump(mode="json") if outcome.next_payload else None
        ),
        countdown=outcome.countdown,
    )


async def _run_embedding_migration(container: Container, job: JobPayloadV1) -> JobExecution:
    """换 Embedding 配置的重建任务：状态与进度由迁移服务写入自己的计划表。"""
    outcome = await container.embedding_migration.run(job)
    return JobExecution(status=outcome.status, reason=outcome.reason)


async def _run_index_rebuild(container: Container, job: JobPayloadV1) -> JobExecution:
    """索引期参数重建：状态与进度由重建服务写入计划表。"""
    outcome = await container.index_rebuild.run(job)
    return JobExecution(status=outcome.status, reason=outcome.reason)


Executor = Callable[[Container, JobPayloadV1], Awaitable[JobExecution]]

# 任务类型 → 执行器。新增任务类型：JobType 追加枚举、JobPayloadV1 追加校验、这里追加分发。
_EXECUTORS: dict[JobType, Executor] = {
    JobType.INGEST_FILE: _run_through_ingestion,
    JobType.CLEANUP_DOCUMENT: _run_through_ingestion,
    JobType.CLEANUP_KB: _run_through_ingestion,
    JobType.MIGRATE_EMBEDDING: _run_embedding_migration,
    JobType.REBUILD_INDEX: _run_index_rebuild,
}


async def execute_job(payload: dict, settings: Settings | None = None) -> JobExecution:
    """执行一个业务任务：构建装配容器 → 分发 → 释放连接。"""
    settings = settings or get_settings()
    try:
        job = JobPayloadV1.model_validate(payload)
    except ValueError as exc:
        # 载荷非法时连任务号都不可信，无法回写业务表，只能让 Celery 记为失败。
        raise UnknownJobError(f"任务载荷非法：{exc}") from exc
    executor = _EXECUTORS.get(job.job_type)
    if executor is None:
        raise UnknownJobError(f"没有执行器：{job.job_type.value}")
    container = build_container(settings)
    try:
        return await executor(container, job)
    finally:
        await container.engine.dispose()


async def sweep_stuck_jobs(settings: Settings | None = None) -> int:
    """卡死巡检：重投「运行中却长时间无心跳」与「排队中却没有消息」的任务，并把需要重新
    投递的载荷交给队列。

    Returns:
        本次重投或判失败的任务数。

    Raises:
        RuntimeError: 有载荷投递失败（任务行已更新，下一次巡检会再试）。
    """
    settings = settings or get_settings()
    container = build_container(settings)
    try:
        result = await container.job_maintenance.sweep_stuck(
            stuck_after=timedelta(seconds=settings.job_stuck_timeout_seconds),
            max_auto_retries=settings.job_max_attempts - 1,
        )
        failed_to_send: list[str] = []
        for payload in result.requeued:
            try:
                await container.ingestion_queue.enqueue(payload)
            except Exception as exc:  # noqa: BLE001 - 一条投递失败不应挡住其余任务
                failed_to_send.append(f"{payload.job_id}: {type(exc).__name__}: {exc}")
        if failed_to_send:
            raise RuntimeError(f"巡检重投时有 {len(failed_to_send)} 条投递失败：{failed_to_send}")
        return len(result.requeued) + len(result.failed)
    finally:
        await container.engine.dispose()
