"""业务任务的执行入口（装配层）：按任务类型分发到各运行时。

这里是**唯一**允许同时 import 多个业务模块实现的地方（与 ``ingest_runtime`` 同级）。
Celery 任务函数（``celery_tasks.py``）只做「同步壳 → 异步体」的转接，业务分发都在这里。

Worker 进程不在启动时连数据库：每执行一个任务才构建一次装配容器，结束即释放连接。
原因是任务体是异步的，每次执行用新的事件循环，连接不能跨循环复用。
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import text

from pyknora.app.container import Container, build_container
from pyknora.contracts.enums import ActorType, JobStatus, JobType
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.knowledge import JobPayloadV1
from pyknora.modules.ingestion.tasks import version_ref_of
from pyknora.settings import Settings, get_settings

logger = logging.getLogger(__name__)

# 进程内超时比 Celery 的软超时略早触发：它走协作式取消，流水线能接住并登记为 TIMEOUT；
# solo 池（Windows）不实现信号超时，这是它唯一生效的任务时限。
TIMEOUT_MARGIN_SECONDS = 5

# 超时兜底：只收敛「仍是运行中」的行。流水线在取消时已经登记过的话，这里一行都不会改。
_TIME_OUT_RUNNING_JOB = text("""
    UPDATE ingest_jobs
       SET status = 'FAILED', last_error_class = 'TIMEOUT', next_retry_at = NULL,
           finished_at = now(), updated_at = now()
     WHERE job_id = :job_id AND workspace_id = :workspace_id AND status = 'RUNNING'
""")
_TIME_OUT_RUNNING_ATTEMPT = text("""
    UPDATE job_attempts
       SET status = 'FAILED', error_class = 'TIMEOUT',
           failure = CAST(:failure AS json), finished_at = now()
     WHERE job_id = :job_id AND workspace_id = :workspace_id AND status = 'RUNNING'
""")


def _job_scope(job: JobPayloadV1) -> dict[str, Any]:
    return {"job_id": job.job_id, "workspace_id": job.workspace_id}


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


async def execute_job_with_timeout(payload: dict, settings: Settings | None = None) -> JobExecution:
    """带任务时限的执行入口（Worker 调用它，而不是直接调 ``execute_job``）。

    超时后取消流水线：流水线在取消时会把任务登记为超时失败；取消恰好落在登记范围之外时，
    由 ``_mark_timed_out`` 兜底补记，任务不会一直停在 RUNNING。
    """
    settings = settings or get_settings()
    limit_seconds = max(int(settings.job_time_limit_seconds) - TIMEOUT_MARGIN_SECONDS, 1)
    try:
        return await asyncio.wait_for(execute_job(payload, settings), timeout=limit_seconds)
    except TimeoutError:
        return await _mark_timed_out(payload, settings, limit_seconds)


async def _mark_timed_out(payload: dict, settings: Settings, limit_seconds: int) -> JobExecution:
    """超时兜底登记：只把「仍是运行中」的任务行收敛为超时失败。

    不走 ``PostgresJobControl.fail``：那套登记会改尝试行、并可能把任务重排，
    对清理 / 重建 / 迁移任务并不适用。流水线在取消时已经登记过的话，这里的条件更新
    一行都不会改，所以对各类任务都安全。
    """
    reason = f"任务执行超过 {limit_seconds} 秒，已按超时终止；请拆分文档后重试"
    try:
        job = JobPayloadV1.model_validate(payload)
        container = build_container(settings)
        try:
            async with container.session_factory() as db:
                conn = await db.connection()
                await conn.execute(_TIME_OUT_RUNNING_JOB, _job_scope(job))
                # 尝试行同样收敛，否则任务详情里会一直显示「运行中」。
                # JSON 列走 text() 时 SQLAlchemy 不做序列化：必须先 dumps 成 JSON 文档再 CAST。
                await conn.execute(
                    _TIME_OUT_RUNNING_ATTEMPT,
                    {
                        **_job_scope(job),
                        "failure": json.dumps({"reason": reason}, ensure_ascii=False),
                    },
                )
                if job.version_id is not None:
                    await container.version_status.mark_failed(
                        AuthContext(
                            request_id=job.request_id,
                            actor_type=ActorType.SERVICE,
                            actor_id=job.actor_id,
                            workspace_id=job.workspace_id,
                        ),
                        version_ref_of(job),
                        conn,
                    )
                await db.commit()
        finally:
            await container.engine.dispose()
    except Exception:  # noqa: BLE001 - 兜底失败不能再抛出新的异常盖住超时结论
        logger.exception("超时兜底登记失败：job_id=%s", payload.get("job_id"))
    return JobExecution(status=JobStatus.FAILED, reason=reason)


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
