"""任务状态读模型：把 ``ingest_jobs`` 与最新一次 ``job_attempts`` 合成 ``JobStatusView``。

为什么不直接返回 ORM 实体：
1. 契约要求返回 ``JobStatusView``（组长已合入 ``contracts/ingestion.py``）；
2. ORM 里还有 ``payload`` 这类内部字段，直接返回会把任务内部结构泄露给前端。

阶段（stage）只存在于 ``job_attempts.current_stage``：任务刚入队、Worker 还没领取时
没有 attempt 行，此时 stage 为 None，前端按"排队中"渲染即可。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pyknora.contracts.enums import IngestStage, JobStatus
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


async def load_job(
    db: AsyncSession, *, job_id: uuid.UUID, workspace_id: uuid.UUID
) -> JobSnapshot | None:
    """读任务状态；不存在或跨工作区返回 None（由调用方统一转 404）。"""
    job = (
        await db.execute(
            select(IngestJob).where(
                IngestJob.job_id == job_id,
                IngestJob.workspace_id == workspace_id,
            )
        )
    ).scalar_one_or_none()
    if job is None:
        # 查询条件同时带 workspace_id：跨租户直接查不到，不泄露"该 job_id 在别处存在"。
        return None

    # 同 job 可能有多条 attempt（重试），取 attempt_no 最大的那条作为"当前"。
    # 不用 started_at 排序：重试可能在同一毫秒发生，时钟精度不够。
    attempt = (
        await db.execute(
            select(JobAttempt)
            .where(JobAttempt.job_id == job_id)
            .order_by(JobAttempt.attempt_no.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    if attempt is None:
        # 入队瞬间的正常状态：api 刚写完 job 行、Worker 还没 claim。
        # 这里若直接报错，前端第一次轮询就会 500。
        view = JobStatusView(
            job_id=job.job_id,
            status=_parse_status(job.status, job.job_id),
            stage=None,
            attempt_no=job.expected_attempt_no,
            failure_reason=None,
        )
    else:
        failure = attempt.failure or {}
        # failure 是 JSON 列，读出来可能是 None 或 dict，两层判断防脏数据触发 AttributeError。
        reason = failure.get("reason") if isinstance(failure, dict) else None
        view = JobStatusView(
            job_id=job.job_id,
            status=_parse_status(attempt.status, job.job_id),
            stage=_parse_stage(attempt.current_stage, job.job_id),
            attempt_no=attempt.attempt_no,
            failure_reason=reason if isinstance(reason, str) else None,
        )
    return JobSnapshot(kb_id=job.kb_id, view=view)
