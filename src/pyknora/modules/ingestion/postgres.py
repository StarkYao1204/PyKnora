"""A 侧真实 Postgres 端口实现：任务状态、原文字节、代次、失效门禁、发布指针。

约定：``tx`` 就是 ``AsyncConnection``（事务单元在 ``session_scope`` 里用
``await session.connection()`` 取得）。所有实现共用调用方传入的这一条连接、**都不 commit**；
提交与回滚由事务单元负责。流水线自己决定何时开新事务：领取即提交（处理中状态可见），
慢活在事务之外，写入与发布放在同一个事务。

本模块只依赖 ``contracts`` 与 SQLAlchemy，不 import 其他业务模块的实现：
嵌入、索引写入、分词、版本状态等跨模块实现由装配层注入（见 ``app/ingest_runtime.py``）。
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from pyknora.contracts.common import Ack
from pyknora.contracts.enums import IngestStage, JobStatus, JobType
from pyknora.contracts.errors import DomainError
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.knowledge import AttemptRef, JobPayloadV1, VersionRef
from pyknora.contracts.retrieval import SearchEntry
from pyknora.modules.ingestion.tasks import FAIL_RETRY, FAIL_STALE, FAIL_TERMINAL, make_attempt


def connection_for(tx: object) -> AsyncConnection:
    """交给 ``PostgresIndexWriter`` 的连接解析函数；本装配里 tx 本身就是连接。"""
    if not isinstance(tx, AsyncConnection):
        raise TypeError("真实入库装配要求 tx 是 AsyncConnection")
    return tx


class StaleAttemptError(RuntimeError):
    """本次尝试已不是任务的当前尝试（被巡检重排或已被更新的尝试取代）。"""


def _scope(payload: JobPayloadV1) -> dict[str, Any]:
    """任务条上 INGEST_FILE 必需的归属四元组（validator 已保证非空）。"""
    return {
        "workspace_id": payload.workspace_id,
        "kb_id": payload.kb_id,
        "document_id": payload.document_id,
        "version_id": payload.version_id,
    }


def _failure(reason: str | None) -> str | None:
    return json.dumps({"reason": reason}, ensure_ascii=False) if reason else None


# ── 领取（事务①）─────────────────────────────────────────────────────────

# 领取：条件更新 + 同时校验工作区/知识库/文档仍有效，任一失效则领不到。
# 领取即清掉下次重试时间：它只描述「排队等待重试」，运行中的任务不该再带着它。
_CLAIM_JOB = text("""
    UPDATE ingest_jobs
       SET status = 'RUNNING', next_retry_at = NULL, updated_at = now()
     WHERE job_id = :job_id AND workspace_id = :workspace_id
       AND status = 'QUEUED' AND expected_attempt_no = :attempt_no
       AND EXISTS (
           SELECT 1 FROM documents d
           JOIN knowledge_bases k
             ON k.kb_id = d.kb_id AND k.workspace_id = d.workspace_id
           WHERE d.document_id = :document_id
             AND d.workspace_id = :workspace_id
             AND d.deleted_at IS NULL AND k.deleted_at IS NULL
       )
       AND EXISTS (
           SELECT 1 FROM document_versions v
           WHERE v.version_id = :version_id AND v.document_id = :document_id
       )
    RETURNING job_id
""")

# 清理、迁移、重建任务的领取：载荷里没有文档 / 版本，不能沿用入库的「必须存活」门禁；
# 只校验任务行本身与尝试号。删除语句自己带软删守卫，误执行也不会误删。
_CLAIM_CLEANUP_JOB = text("""
    UPDATE ingest_jobs
       SET status = 'RUNNING', next_retry_at = NULL, updated_at = now()
     WHERE job_id = :job_id AND workspace_id = :workspace_id
       AND status = 'QUEUED' AND expected_attempt_no = :attempt_no
    RETURNING job_id
""")

# 领取失败后任务行仍是「排队中且尝试号一致」：拦住它的是失效门禁（文档 / 知识库已删除、
# 版本不存在）。这类任务不会再有任何流程推进，若原样留着会被巡检当作丢消息无限补投，
# 所以直接收敛为 CANCELLED。
_CANCEL_UNCLAIMABLE_JOB = text("""
    UPDATE ingest_jobs
       SET status = 'CANCELLED', next_retry_at = NULL, finished_at = now(), updated_at = now()
     WHERE job_id = :job_id AND workspace_id = :workspace_id
       AND status = 'QUEUED' AND expected_attempt_no = :attempt_no
    RETURNING job_id
""")

# 同一 (job_id, attempt_no) 重投时复用同一行并重置为 RUNNING，attempt_id 由 uuid5 稳定推导。
_UPSERT_ATTEMPT = text("""
    INSERT INTO job_attempts
        (attempt_id, job_id, workspace_id, attempt_no, status, started_at)
    VALUES (:attempt_id, :job_id, :workspace_id, :attempt_no, 'RUNNING', now())
    ON CONFLICT (job_id, attempt_no) DO UPDATE
        SET status = 'RUNNING', current_stage = NULL, failure = NULL, error_class = NULL,
            started_at = now(), finished_at = NULL
    RETURNING attempt_id
""")

# ── 阶段与心跳 ──────────────────────────────────────────────────────────

_STAGE = text("""
    UPDATE job_attempts
       SET current_stage = :stage
     WHERE attempt_id = :attempt_id AND status = 'RUNNING'
""")

# 每个阶段刷新任务行的 updated_at：巡检据此区分「慢」与「卡死」。
_HEARTBEAT = text("""
    UPDATE ingest_jobs
       SET updated_at = now()
     WHERE job_id = :job_id AND status = 'RUNNING'
""")

# ── 终结（事务②的最后一笔）─────────────────────────────────────────────

# JSON 列走 text() 时 SQLAlchemy 不做序列化：必须自己 dumps 并显式 CAST，
# 否则 asyncpg 会把 dict 当成字符串参数报错（成功路径的 NULL 也靠 CAST 定类型）。
_FINISH_ATTEMPT = text("""
    UPDATE job_attempts
       SET status = :status, failure = CAST(:failure AS json), finished_at = now()
     WHERE attempt_id = :attempt_id AND status = 'RUNNING'
""")

# 带尝试号条件：只有「仍是当前尝试」才能把任务判为成功；否则一行都更新不到。
# 成功时清掉重试过程中留下的错误类别与下次重试时间，避免终态任务还带着「上次失败」的字段。
_FINISH_JOB = text("""
    UPDATE ingest_jobs
       SET status = :status, last_error_class = NULL, next_retry_at = NULL,
           updated_at = now(), finished_at = now()
     WHERE job_id = :job_id AND workspace_id = :workspace_id
       AND status = 'RUNNING' AND expected_attempt_no = :attempt_no
""")

# ── 失败登记（事务③）────────────────────────────────────────────────────

_FAIL_ATTEMPT = text("""
    UPDATE job_attempts
       SET status = 'FAILED', error_class = :error_class,
           failure = CAST(:failure AS json), finished_at = now()
     WHERE attempt_id = :attempt_id AND status = 'RUNNING'
""")

# 瞬时错误：排回队列等退避后再投。预算（auto_retries）在 SQL 里判断，
# 并发下也不会多给一次机会。
_RESCHEDULE_JOB = text("""
    UPDATE ingest_jobs
       SET status = 'QUEUED',
           expected_attempt_no = expected_attempt_no + 1,
           next_retry_at = now() + (:delay * interval '1 second'),
           last_error_class = :error_class,
           auto_retries = auto_retries + 1,
           updated_at = now()
     WHERE job_id = :job_id AND workspace_id = :workspace_id
       AND status = 'RUNNING' AND expected_attempt_no = :attempt_no
       AND auto_retries < :max_auto_retries
""")

_FAIL_JOB = text("""
    UPDATE ingest_jobs
       SET status = 'FAILED', finished_at = now(), next_retry_at = NULL,
           last_error_class = :error_class, updated_at = now()
     WHERE job_id = :job_id AND workspace_id = :workspace_id
       AND status = 'RUNNING' AND expected_attempt_no = :attempt_no
""")

# 因失效门禁被取消的任务：补一条已关闭的尝试，把原因带给任务详情接口。
_CANCELLED_ATTEMPT = text("""
    INSERT INTO job_attempts
        (attempt_id, job_id, workspace_id, attempt_no, status, current_stage, failure, started_at, finished_at)
    VALUES (:attempt_id, :job_id, :workspace_id, :attempt_no, 'CANCELLED', 'QUEUED',
            CAST(:failure AS json), now(), now())
    ON CONFLICT (job_id, attempt_no) DO UPDATE
        SET status = 'CANCELLED', current_stage = 'QUEUED', failure = EXCLUDED.failure, finished_at = now()
""")

_UNCLAIMABLE_REASON = "任务目标已失效（文档或知识库已删除），未执行"


async def _cancel_queued(conn: AsyncConnection, payload: JobPayloadV1, reason: str) -> bool:
    """仅在任务仍是「排队中且尝试号一致」时把它收敛为 CANCELLED，并记下原因。"""
    attempt = make_attempt(payload)
    params = {
        "attempt_id": attempt.attempt_id,
        "job_id": payload.job_id,
        "workspace_id": payload.workspace_id,
        "attempt_no": payload.expected_attempt_no,
        "failure": json.dumps({"reason": reason}, ensure_ascii=False),
    }
    cancelled = await conn.execute(_CANCEL_UNCLAIMABLE_JOB, params)
    if cancelled.scalar_one_or_none() is None:
        return False
    await conn.execute(_CANCELLED_ATTEMPT, params)
    return True


class PostgresJobControl:
    """``JobControl`` 的 Postgres 实现：条件领取、阶段与心跳、条件终结、失败登记。"""

    async def claim(self, payload: JobPayloadV1, tx: object) -> AttemptRef | None:
        conn = connection_for(tx)
        # 清理、迁移、重建任务的载荷没有文档 / 版本，只校验任务行本身；入库任务才走存活门禁。
        no_gate = payload.job_type in (
            JobType.CLEANUP_DOCUMENT,
            JobType.CLEANUP_KB,
            JobType.MIGRATE_EMBEDDING,
            JobType.REBUILD_INDEX,
        )
        attempt = make_attempt(payload)
        scope = {
            **_scope(payload),
            "job_id": payload.job_id,
            "attempt_no": payload.expected_attempt_no,
        }
        result = await conn.execute(_CLAIM_CLEANUP_JOB if no_gate else _CLAIM_JOB, scope)
        if result.scalar_one_or_none() is None:
            # 已被别的 Worker 领走或尝试号过期：不动任务行；只是门禁拦住：收敛为 CANCELLED。
            await _cancel_queued(conn, payload, _UNCLAIMABLE_REASON)
            return None
        await conn.execute(
            _UPSERT_ATTEMPT,
            {
                "attempt_id": attempt.attempt_id,
                "job_id": payload.job_id,
                "workspace_id": payload.workspace_id,
                "attempt_no": payload.expected_attempt_no,
            },
        )
        return attempt

    async def cancel_queued(self, payload: JobPayloadV1, reason: str, tx: object) -> bool:
        """把仍在排队的任务收敛为 CANCELLED。

        计划已失效或已结束的迁移 / 重建任务走这里：否则任务行永远停在 QUEUED，
        被巡检当作丢消息无限补投。任务已不在排队（别的 Worker 领走或尝试号已变）时不做任何事。
        """
        return await _cancel_queued(connection_for(tx), payload, reason)

    async def stage(self, attempt: AttemptRef, stage: IngestStage, tx: object) -> None:
        conn = connection_for(tx)
        await conn.execute(_STAGE, {"attempt_id": attempt.attempt_id, "stage": stage.value})
        await conn.execute(_HEARTBEAT, {"job_id": attempt.job_id})

    async def finish(
        self, attempt: AttemptRef, status: JobStatus, reason: str | None, tx: object
    ) -> None:
        conn = connection_for(tx)
        attempt_result = await conn.execute(
            _FINISH_ATTEMPT,
            {
                "attempt_id": attempt.attempt_id,
                "status": status.value,
                "failure": _failure(reason),
            },
        )
        job_result = await conn.execute(
            _FINISH_JOB,
            {
                "job_id": attempt.job_id,
                "workspace_id": attempt.workspace_id,
                "status": status.value,
                "attempt_no": attempt.attempt_no,
            },
        )
        if attempt_result.rowcount != 1 or job_result.rowcount != 1:
            # 抛错让提交事务整体回滚：过期尝试写进来的索引与切片不能留下。
            raise StaleAttemptError(
                f"尝试 {attempt.attempt_id} 已不是任务 {attempt.job_id} 的当前尝试，拒绝终结"
            )

    async def fail(
        self,
        payload: JobPayloadV1,
        attempt: AttemptRef,
        *,
        error_class: str,
        reason: str,
        retryable: bool,
        retry_delay_s: int,
        max_auto_retries: int,
        tx: object,
    ) -> str:
        """登记失败。先关掉本次尝试，再决定任务回队列还是判失败。

        两步都带「任务仍在运行且尝试号一致」的条件：本尝试已被巡检重排、或已被更新的
        尝试取代时，一行都不会改，返回 FAIL_STALE，调用方不要再去动版本状态。
        """
        conn = connection_for(tx)
        await conn.execute(
            _FAIL_ATTEMPT,
            {
                "attempt_id": attempt.attempt_id,
                "error_class": error_class,
                "failure": _failure(reason),
            },
        )
        scope = {
            "job_id": payload.job_id,
            "workspace_id": payload.workspace_id,
            "attempt_no": attempt.attempt_no,
            "error_class": error_class,
        }
        if retryable:
            rescheduled = await conn.execute(
                _RESCHEDULE_JOB,
                {**scope, "delay": retry_delay_s, "max_auto_retries": max_auto_retries},
            )
            if rescheduled.rowcount == 1:
                return FAIL_RETRY
        failed = await conn.execute(_FAIL_JOB, scope)
        return FAIL_TERMINAL if failed.rowcount == 1 else FAIL_STALE


_FETCH_BLOB = text("""
    SELECT content FROM source_blobs
     WHERE version_id = :version_id AND workspace_id = :workspace_id
""")


class PostgresSourceBytes:
    """``SourceBytes`` 的 Postgres 实现：按版本 ID 取原始字节。"""

    async def fetch(self, payload: JobPayloadV1, tx: object) -> bytes:
        result = await connection_for(tx).execute(_FETCH_BLOB, _scope(payload))
        content = result.scalar_one_or_none()
        if content is None:
            raise DomainError("NOT_FOUND", "该文档版本没有原文快照，无法解析")
        return bytes(content)


_ACTIVE_GENERATION = text("""
    SELECT id FROM index_generations
     WHERE workspace_id = :workspace_id AND kb_id = :kb_id
       AND status IN ('ACTIVE', 'BUILDING')
     ORDER BY (status = 'ACTIVE') DESC, created_at DESC
     LIMIT 1
""")


class PostgresGenerationResolver:
    """``GenerationResolver`` 的 Postgres 实现：只读取当前可写代次，不自己造代次。

    代次的创建/校验/生效归 C 的 ``GenerationPort.start_build / activate``；
    A 只是把当前代次 ID 传给索引写入端口。
    """

    async def active_generation(self, payload: JobPayloadV1, tx: object) -> uuid.UUID:
        result = await connection_for(tx).execute(
            _ACTIVE_GENERATION,
            {"workspace_id": payload.workspace_id, "kb_id": payload.kb_id},
        )
        generation_id = result.scalar_one_or_none()
        if generation_id is None:
            raise DomainError(
                "INVALID_STATE", "知识库尚无生效索引代次，需先由检索线 start_build/activate"
            )
        return generation_id


# 写 SQL 之前的最后一道门禁：attempt 必须仍 RUNNING，且文档/版本/知识库未被删除。
_ASSERT_CURRENT_ATTEMPT = text("""
    SELECT 1
      FROM job_attempts a
      JOIN ingest_jobs j
        ON j.job_id = a.job_id AND j.workspace_id = a.workspace_id
     WHERE a.attempt_id = :attempt_id
       AND a.workspace_id = :workspace_id
       AND a.job_id = :job_id
       AND a.attempt_no = :attempt_no
       AND a.status = 'RUNNING' AND j.status = 'RUNNING'
       AND EXISTS (
           SELECT 1 FROM documents d
           JOIN knowledge_bases k
             ON k.kb_id = d.kb_id AND k.workspace_id = d.workspace_id
           WHERE d.document_id = :document_id
             AND d.workspace_id = :workspace_id
             AND d.deleted_at IS NULL AND k.deleted_at IS NULL
       )
       AND EXISTS (
           SELECT 1 FROM document_versions v
           WHERE v.version_id = :version_id AND v.document_id = :document_id
       )
""")


async def assert_current_attempt(attempt: AttemptRef, first: SearchEntry, tx: object) -> None:
    """``PostgresIndexWriter`` 的失效门禁回调，在写索引前用同一事务复核。"""
    ref = first.ref
    if (ref.workspace_id, ref.version_id) != (attempt.workspace_id, attempt.target_id):
        raise DomainError("INVALID_STATE", "索引批次与当前入库尝试的目标版本不一致")
    result = await connection_for(tx).execute(
        _ASSERT_CURRENT_ATTEMPT,
        {
            "attempt_id": attempt.attempt_id,
            "workspace_id": attempt.workspace_id,
            "job_id": attempt.job_id,
            "attempt_no": attempt.attempt_no,
            "document_id": ref.document_id,
            "version_id": ref.version_id,
        },
    )
    if result.scalar_one_or_none() is None:
        raise DomainError("INVALID_STATE", "入库尝试已失效或目标版本不可用，拒绝写入索引")


# ── 发布（带版本序号保护）─────────────────────────────────────────────────

# 先锁文档行：同一文档的两个版本并发完成时，发布判断在这里串行化。
_LOCK_DOCUMENT = text("""
    SELECT document_id FROM documents
     WHERE document_id = :document_id AND workspace_id = :workspace_id AND kb_id = :kb_id
       AND deleted_at IS NULL
     FOR UPDATE
""")

# 只有当本版本是该文档「最新的未失败版本」时才切生效指针：
# 已有更新的版本在排队、解析中或已就绪 → 旧版本晚到，不切（否则会把新内容拨回去）。
# 更新的版本若已失败则不挡路：它不会再生效，旧版本仍应顶上。
_ACTIVATE_VERSION = text("""
    UPDATE documents
       SET active_version_id = :version_id
     WHERE document_id = :document_id AND workspace_id = :workspace_id
       AND kb_id = :kb_id AND deleted_at IS NULL
       AND EXISTS (
           SELECT 1 FROM document_versions v
           WHERE v.version_id = :version_id AND v.document_id = :document_id
       )
       AND NOT EXISTS (
           SELECT 1 FROM document_versions n
           WHERE n.document_id = :document_id
             AND n.status <> 'FAILED'
             AND n.version_no > (SELECT version_no FROM document_versions
                                  WHERE version_id = :version_id)
       )
    RETURNING document_id
""")

_MARK_VERSION_READY = text("""
    UPDATE document_versions
       SET status = 'READY'
     WHERE version_id = :version_id AND document_id = :document_id
""")


class PostgresPublisher:
    """``PublishPort`` 的 Postgres 实现：索引就绪后把发布指针切到新版本并置 READY。

    写入与切换在同一事务：切换失败则索引一并回滚，旧版本继续服务。
    删除态文档、不存在或不属于该文档的版本一律拒绝发布；
    已有更新版本时不切指针，但本版本仍置 READY（已建索引，只是不再生效）。
    """

    async def activate_version(self, ctx: AuthContext, ref: VersionRef, tx: object) -> Ack:
        if ctx.workspace_id != ref.workspace_id:
            raise DomainError("FORBIDDEN", "发布请求跨工作区")
        params = {
            "workspace_id": ref.workspace_id,
            "kb_id": ref.kb_id,
            "document_id": ref.document_id,
            "version_id": ref.version_id,
        }
        conn = connection_for(tx)
        locked = await conn.execute(_LOCK_DOCUMENT, params)
        if locked.scalar_one_or_none() is None:
            raise DomainError("INVALID_STATE", "文档不可发布或目标版本不存在")
        await conn.execute(
            _ACTIVATE_VERSION,
            params,
        )
        await conn.execute(
            _MARK_VERSION_READY,
            {"version_id": ref.version_id, "document_id": ref.document_id},
        )
        return Ack()
