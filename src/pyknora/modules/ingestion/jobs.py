"""任务状态读模型：把 ``ingest_jobs`` 与最新一次 ``job_attempts`` 合成 ``JobStatusView``。

为什么不直接返回 ORM 实体：
1. 契约要求返回 ``JobStatusView``（组长已合入 ``contracts/ingestion.py``）；
2. ORM 里还有 ``payload`` 这类内部字段，直接返回会把任务内部结构泄露给前端。

状态以**任务行**为准：等待重试时任务是 QUEUED，而最新一次尝试是 FAILED——
这时用 ``will_retry`` 与 ``next_retry_at`` 说明「这是一次重试」，而不是报成失败。
阶段（stage）只存在于 ``job_attempts.current_stage``：尝试在运行时才有意义。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pyknora.contracts.enums import IngestStage, JobStatus, JobType
from pyknora.contracts.ingestion import JobStatusView

from .models import IngestJob, JobAttempt


class JobStateError(RuntimeError):
    """库里的任务状态值不在契约枚举内（历史脏数据或枚举升级遗留）。"""


@dataclass(frozen=True)
class JobSnapshot:
    """任务快照：``kb_id`` 供鉴权，``view`` 供响应。

    ``JobStatusView`` 契约里没有 ``kb_id``（不该暴露给前端），但接口需要它做库级
    鉴权，所以用一个内部 dataclass 承载，既不污染响应形状也不额外查一次库。
    """

    kb_id: uuid.UUID | None
    # 发起这次上传的用户；普通用户只能看到自己发起的任务。
    actor_id: uuid.UUID | None
    view: JobStatusView


def _parse_stage(raw: str | None, job_id: uuid.UUID) -> IngestStage | None:
    """字符串 → IngestStage；空值与未知值分别处理。"""
    if raw is None:
        return None
    try:
        return IngestStage(raw)
    except ValueError as exc:
        raise JobStateError(
            f"任务 {job_id} 的阶段值 '{raw}' 不在 IngestStage 枚举内（ValueError）"
        ) from exc


def _parse_status(raw: str, job_id: uuid.UUID) -> JobStatus:
    """字符串 → JobStatus；未知值给出带任务 ID 的中文错误。"""
    try:
        return JobStatus(raw)
    except ValueError as exc:
        raise JobStateError(
            f"任务 {job_id} 的状态值 '{raw}' 不在 JobStatus 枚举内（ValueError）"
        ) from exc


def _failure_reason(attempt: JobAttempt | None) -> str | None:
    """最新一次尝试的失败原因；failure 是 JSON 列，读出来可能是 None 或 dict。"""
    if attempt is None or not isinstance(attempt.failure, dict):
        return None
    reason = attempt.failure.get("reason")
    return reason if isinstance(reason, str) else None


async def load_open_job(
    db: AsyncSession, *, workspace_id: uuid.UUID, version_id: uuid.UUID
) -> IngestJob | None:
    """该版本仍在排队或执行中的入库任务。

    同一版本重复上传时复用它，不再新建任务：否则同一版本会被并行入库两遍，
    版本状态也会在执行中被翻回「排队中」。
    """
    return (
        (
            await db.execute(
                select(IngestJob).where(
                    IngestJob.workspace_id == workspace_id,
                    IngestJob.target_id == version_id,
                    IngestJob.job_type == JobType.INGEST_FILE.value,
                    IngestJob.status.in_([JobStatus.QUEUED.value, JobStatus.RUNNING.value]),
                )
            )
        )
        .scalars()
        .first()
    )


async def load_job(
    db: AsyncSession, *, job_id: uuid.UUID, workspace_id: uuid.UUID
) -> JobSnapshot | None:
    """读任务状态；不存在或跨工作区返回 None（由调用方统一转 404）。"""
    job = (
        (
            await db.execute(
                select(IngestJob).where(
                    IngestJob.job_id == job_id,
                    IngestJob.workspace_id == workspace_id,
                )
            )
        )
        .scalars()
        .first()
    )
    if job is None:
        # 查询条件同时带 workspace_id：跨租户直接查不到，不泄露"该 job_id 在别处存在"。
        return None

    # 同 job 可能有多条 attempt（重试），取 attempt_no 最大的那条作为"当前"。
    # 不用 started_at 排序：重试可能在同一毫秒发生，时钟精度不够。
    attempt = (
        (
            await db.execute(
                select(JobAttempt)
                .where(JobAttempt.job_id == job_id)
                .order_by(JobAttempt.attempt_no.desc())
                .limit(1)
            )
        )
        .scalars()
        .first()
    )

    raw_actor = job.payload.get("actor_id") if isinstance(job.payload, dict) else None
    try:
        actor_id = uuid.UUID(str(raw_actor)) if raw_actor else None
    except ValueError:
        actor_id = None
    status = _parse_status(job.status, job.job_id)
    running = status is JobStatus.RUNNING and attempt is not None
    view = JobStatusView(
        job_id=job.job_id,
        status=status,
        # 只有运行中的尝试才有「当前阶段」；排队与终态不报阶段。
        stage=_parse_stage(attempt.current_stage, job.job_id) if running else None,
        attempt_no=job.expected_attempt_no,
        failure_reason=_failure_reason(attempt),
        error_class=job.last_error_class,
        # 排队中且带有下次重试时间 → 这是一次自动重试（手动重试不设该时间，最新尝试也未必失败）。
        will_retry=status is JobStatus.QUEUED and job.next_retry_at is not None,
        next_retry_at=job.next_retry_at,
    )
    return JobSnapshot(kb_id=job.kb_id, actor_id=actor_id, view=view)
