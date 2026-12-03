"""A 侧真实 Postgres 端口实现：任务状态、原文字节、代次、失效门禁、发布指针。

约定：``tx`` 就是 ``AsyncConnection``（装配层在 ``session_scope`` 里用
``await session.connection()`` 取得）。所有实现共用这一条连接、**都不 commit**；
提交与回滚由 ``session_scope`` 统一负责，任一步失败整批回滚。

本模块只依赖 ``contracts`` 与 SQLAlchemy，不 import 其他业务模块的实现：
嵌入、索引写入、分词等跨模块实现由装配层注入（见 ``app/ingest_runtime.py``）。
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from pyknora.contracts.common import Ack
from pyknora.contracts.enums import IngestStage, JobStatus
from pyknora.contracts.errors import DomainError
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.knowledge import AttemptRef, JobPayloadV1, VersionRef
from pyknora.contracts.retrieval import SearchEntry
from pyknora.modules.ingestion.tasks import make_attempt


def connection_for(tx: object) -> AsyncConnection:
    """交给 ``PostgresIndexWriter`` 的连接解析函数；本装配里 tx 本身就是连接。"""
    if not isinstance(tx, AsyncConnection):
        raise TypeError("真实入库装配要求 tx 是 AsyncConnection")
    return tx


def _scope(payload: JobPayloadV1) -> dict[str, Any]:
    """任务条上 INGEST_FILE 必需的归属四元组（validator 已保证非空）。"""
    return {
        "workspace_id": payload.workspace_id,
        "kb_id": payload.kb_id,
        "document_id": payload.document_id,
        "version_id": payload.version_id,
    }


# 领取：条件更新 + 同时校验工作区/知识库/文档/版本仍有效，任一失效则领不到。
_CLAIM_JOB = text("""
    UPDATE ingest_jobs
       SET status = 'RUNNING', updated_at = now()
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

# 同一 (job_id, attempt_no) 重投时复用同一行并重置为 RUNNING，attempt_id 由 uuid5 稳定推导。
_UPSERT_ATTEMPT = text("""
    INSERT INTO job_attempts
        (attempt_id, job_id, workspace_id, attempt_no, status, started_at)
    VALUES (:attempt_id, :job_id, :workspace_id, :attempt_no, 'RUNNING', now())
    ON CONFLICT (job_id, attempt_no) DO UPDATE
        SET status = 'RUNNING', current_stage = NULL, failure = NULL,
            started_at = now(), finished_at = NULL
    RETURNING attempt_id
""")

_STAGE = text("""
    UPDATE job_attempts
       SET current_stage = :stage
     WHERE attempt_id = :attempt_id AND status = 'RUNNING'
""")

# JSON 列走 text() 时 SQLAlchemy 不做序列化：必须自己 dumps 并显式 CAST，
# 否则 asyncpg 会把 dict 当成字符串参数报错（成功路径的 NULL 也靠 CAST 定类型）。
_FINISH_ATTEMPT = text("""
    UPDATE job_attempts
       SET status = :status, failure = CAST(:failure AS json), finished_at = now()
     WHERE attempt_id = :attempt_id
""")

_FINISH_JOB = text("""
    UPDATE ingest_jobs
       SET status = :status, updated_at = now()
     WHERE job_id = :job_id AND workspace_id = :workspace_id
""")

# 主事务失败回滚时，claim 插入的 job_attempts 行也会一起消失；
# 另起事务登记失败必须用 UPSERT，否则只 UPDATE 会找不到行、失败状态静默丢失。
_RECORD_FAILURE = text("""
    INSERT INTO job_attempts
        (attempt_id, job_id, workspace_id, attempt_no, status, failure,
         started_at, finished_at)
    VALUES (:attempt_id, :job_id, :workspace_id, :attempt_no, 'FAILED',
            CAST(:failure AS json), now(), now())
    ON CONFLICT (job_id, attempt_no) DO UPDATE
        SET status = 'FAILED', failure = EXCLUDED.failure, finished_at = now()
""")


class PostgresJobControl:
    """``JobControl`` 的 Postgres 实现：条件领取、阶段上报、终结，全在同一事务。"""

    async def claim(self, payload: JobPayloadV1, tx: object) -> AttemptRef | None:
        conn = connection_for(tx)
        result = await conn.execute(
            _CLAIM_JOB,
            {
                **_scope(payload),
                "job_id": payload.job_id,
                "attempt_no": payload.expected_attempt_no,
            },
        )
        if result.scalar_one_or_none() is None:
            return None  # 任务已被领取/尝试号过期，或工作区/库/文档/版本已失效
        attempt = make_attempt(payload)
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

    async def stage(self, attempt: AttemptRef, stage: IngestStage, tx: object) -> None:
        await connection_for(tx).execute(
            _STAGE, {"attempt_id": attempt.attempt_id, "stage": stage.value}
        )

    async def finish(
        self, attempt: AttemptRef, status: JobStatus, reason: str | None, tx: object
    ) -> None:
        conn = connection_for(tx)
        failure = json.dumps({"reason": reason}) if reason else None
        await conn.execute(
            _FINISH_ATTEMPT,
            {
                "attempt_id": attempt.attempt_id,
                "status": status.value,
                "failure": failure,
            },
        )
        await conn.execute(
            _FINISH_JOB,
            {
                "job_id": attempt.job_id,
                "workspace_id": attempt.workspace_id,
                "status": status.value,
            },
        )

    async def record_failure(self, payload: JobPayloadV1, reason: str | None, tx: object) -> None:
        """主事务回滚后，在独立事务里补写失败状态（UPSERT，容忍尝试行不存在）。"""
        attempt = make_attempt(payload)
        conn = connection_for(tx)
        await conn.execute(
            _RECORD_FAILURE,
            {
                "attempt_id": attempt.attempt_id,
                "job_id": payload.job_id,
                "workspace_id": payload.workspace_id,
                "attempt_no": payload.expected_attempt_no,
                "failure": json.dumps({"reason": reason}) if reason else None,
            },
        )
        await conn.execute(
            _FINISH_JOB,
            {
                "job_id": payload.job_id,
                "workspace_id": payload.workspace_id,
                "status": JobStatus.FAILED.value,
            },
        )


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


_ACTIVATE_VERSION = text("""
    UPDATE documents
       SET active_version_id = :version_id
     WHERE document_id = :document_id AND workspace_id = :workspace_id
       AND kb_id = :kb_id AND deleted_at IS NULL
       AND EXISTS (
           SELECT 1 FROM document_versions v
           WHERE v.version_id = :version_id AND v.document_id = :document_id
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
    删除态文档、不存在或不属于该文档的版本一律拒绝发布。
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
        result = await conn.execute(_ACTIVATE_VERSION, params)
        if result.scalar_one_or_none() is None:
            raise DomainError("INVALID_STATE", "文档不可发布或目标版本不存在")
        await conn.execute(
            _MARK_VERSION_READY,
            {"version_id": ref.version_id, "document_id": ref.document_id},
        )
        return Ack()
