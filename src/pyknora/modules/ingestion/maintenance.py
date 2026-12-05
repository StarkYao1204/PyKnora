"""任务维护：卡死巡检与手动重试。

巡检只看两类非终态任务：
- RUNNING 且超过 ``stuck_after`` 没有心跳：本次尝试判为 STUCK；还有自动重试预算就重排，
  否则任务与版本一起判失败。
- QUEUED 且超过 ``stuck_after`` 没人领取（broker 丢消息、Worker 没起来）：原样补投。

时间比较放在应用层：只取非终态任务（数量很少），避免 PG 与 SQLite 的时间函数差异。
任务表归本模块；文档版本的状态通过 ``VersionStatusPort`` 写入（表归 knowledge 模块）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import bindparam, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.enums import ActorType, JobStatus, JobType
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.knowledge import JobPayloadV1, VersionStatusPort
from pyknora.modules.ingestion.failures import STUCK
from pyknora.modules.ingestion.models import IngestJob, JobAttempt
from pyknora.modules.ingestion.tasks import make_attempt, version_ref_of
from pyknora.shared.web.errors import invalid_state, not_found

_STUCK_REASON = "运行中长时间没有心跳，被巡检判定为卡死"

# 进度与候选代次记在计划表里的任务：重新执行等于从头再来，重试入口在「检索与索引」页，
# 走任务重试只会得到一个没有计划可以推进的僵尸任务。
_PLAN_JOB_TYPES = frozenset({JobType.MIGRATE_EMBEDDING.value, JobType.REBUILD_INDEX.value})


@dataclass(frozen=True)
class SweepResult:
    """一次巡检的结论。``requeued`` 是需要重新投递的载荷（任务行已更新）。"""

    requeued: list[JobPayloadV1] = field(default_factory=list)
    failed: list[uuid.UUID] = field(default_factory=list)


def _as_utc(value: datetime) -> datetime:
    """SQLite 读回来的是不带时区的 UTC；统一成带时区的 UTC 再做比较。"""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _service_context(payload: JobPayloadV1) -> AuthContext:
    return AuthContext(
        request_id=payload.request_id,
        actor_type=ActorType.SERVICE,
        actor_id=payload.actor_id,
        workspace_id=payload.workspace_id,
    )


def _stored_payload(job: IngestJob) -> JobPayloadV1:
    """任务行的载荷；尝试号以**列**为准。

    自动重试由一条 SQL 只递增 ``expected_attempt_no`` 列、不回写载荷 JSON，
    所以任何从任务行取载荷的地方都要用列里的尝试号覆盖。
    """
    base = JobPayloadV1.model_validate(job.payload)
    return base.model_copy(update={"expected_attempt_no": job.expected_attempt_no})


class JobMaintenance:
    """巡检与手动重试；每次调用一个事务。"""

    def __init__(
        self, session_factory: sessionmaker[AsyncSession], version_status: VersionStatusPort
    ) -> None:
        self._session_factory = session_factory
        self._version_status = version_status

    async def sweep_stuck(self, *, stuck_after: timedelta, max_auto_retries: int) -> SweepResult:
        """重投卡死与丢消息的任务；重试预算耗尽的判失败。

        时间判断一律用**数据库时钟**：心跳与 ``next_retry_at`` 都是数据库 ``now()`` 写的，
        拿应用时钟去比，两个时钟只要有一点偏差就会误判。
        """
        seconds = max(int(stuck_after.total_seconds()), 0)
        result = SweepResult()
        async with self._session_factory() as db:
            if db.get_bind().dialect.name == "postgresql":
                # 过期判断在数据库里做（两个时钟必须同源）；secs 是配置里的整数，用绑定参数传入。
                stale = IngestJob.updated_at <= func.now() - text(
                    "make_interval(secs => :secs)"
                ).bindparams(bindparam("secs", seconds))
            else:
                stale = IngestJob.updated_at <= func.datetime("now", f"-{seconds} seconds")
            jobs = (
                (
                    await db.execute(
                        select(IngestJob).where(
                            IngestJob.status.in_([JobStatus.QUEUED.value, JobStatus.RUNNING.value]),
                            stale,
                        )
                    )
                )
                .scalars()
                .all()
            )
            if not jobs:
                return result
            now = _as_utc((await db.execute(select(func.now()))).scalar_one())
            for job in jobs:
                payload = _stored_payload(job)
                if job.status == JobStatus.RUNNING.value:
                    await self._close_stuck_attempt(db, payload, now)
                    if job.auto_retries < max_auto_retries:
                        next_payload = self._reschedule(job, payload, now)
                        if payload.version_id is not None:
                            await self._version_status.mark_queued(
                                _service_context(payload), version_ref_of(payload), db
                            )
                        result.requeued.append(next_payload)
                    else:
                        job.status = JobStatus.FAILED.value
                        job.last_error_class = STUCK
                        job.finished_at = now
                        job.updated_at = now
                        result.failed.append(job.job_id)
                        if payload.version_id is not None:
                            await self._version_status.mark_failed(
                                _service_context(payload), version_ref_of(payload), db
                            )
                else:
                    # 还在等退避的重试不算丢消息。
                    if job.next_retry_at is not None and _as_utc(job.next_retry_at) > now:
                        continue
                    # 刷新更新时间，避免下一次巡检重复补投同一条。
                    job.updated_at = now
                    result.requeued.append(payload)
            await db.commit()
        return result

    @staticmethod
    async def _close_stuck_attempt(db: AsyncSession, payload: JobPayloadV1, now: datetime) -> None:
        """把当前尝试关掉并记为 STUCK；只动仍在运行的那一行。"""
        attempt = make_attempt(payload)
        await db.execute(
            update(JobAttempt)
            .where(
                JobAttempt.attempt_id == attempt.attempt_id,
                JobAttempt.status == JobStatus.RUNNING.value,
            )
            .values(
                status=JobStatus.FAILED.value,
                error_class=STUCK,
                failure={"reason": _STUCK_REASON},
                finished_at=now,
            )
        )

    @staticmethod
    def _reschedule(job: IngestJob, payload: JobPayloadV1, now: datetime) -> JobPayloadV1:
        next_payload = payload.model_copy(
            update={"expected_attempt_no": payload.expected_attempt_no + 1}
        )
        job.payload = next_payload.model_dump(mode="json")
        job.status = JobStatus.QUEUED.value
        job.expected_attempt_no = next_payload.expected_attempt_no
        job.next_retry_at = now
        job.last_error_class = STUCK
        job.auto_retries = (job.auto_retries or 0) + 1
        job.updated_at = now
        return next_payload

    async def retry(self, *, job_id: uuid.UUID, workspace_id: uuid.UUID) -> JobPayloadV1:
        """手动重试一个已失败的任务：重新排队并返回要投递的载荷。

        Raises:
            DomainError: 任务不存在或不属于该工作区（404）；任务不是失败终态（409）。
        """
        async with self._session_factory() as db:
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
                raise not_found("任务不存在。")
            if job.status != JobStatus.FAILED.value:
                raise invalid_state("只有已失败的任务可以重试。")
            job_type = job.payload.get("job_type") if isinstance(job.payload, dict) else None
            if job_type in _PLAN_JOB_TYPES:
                raise invalid_state("索引迁移 / 重建任务请在「检索与索引」页重新发起。")
            # 与巡检一样用数据库时钟，避免应用与数据库时钟偏差。
            now = _as_utc((await db.execute(select(func.now()))).scalar_one())
            payload = _stored_payload(job)
            next_payload = payload.model_copy(
                update={"expected_attempt_no": payload.expected_attempt_no + 1}
            )
            job.payload = next_payload.model_dump(mode="json")
            job.status = JobStatus.QUEUED.value
            job.expected_attempt_no = next_payload.expected_attempt_no
            # 手动重试给一份全新的自动重试预算。
            job.auto_retries = 0
            job.next_retry_at = None
            job.last_error_class = None
            job.updated_at = now
            if payload.version_id is not None:
                await self._version_status.mark_queued(
                    _service_context(payload), version_ref_of(payload), db
                )
            await db.commit()
        return next_payload
