"""删除清理的登记与执行支撑（D7）。

两件事：
- ``CleanupScheduler``：实现 ``ContentMaintenance``。在调用方事务内写
  ``ingest_jobs``（QUEUED），返回载荷；提交后由调用方 ``dispatch`` 尽力投递。
  投递失败只记日志——任务行还在，巡检会按「QUEUED 超时」补投。
- ``CleanupStore``：分批删除本模块自己的切片正文（``document_chunks``）与
  原件（``source_blobs``）。每条删除都带「目标文档 / 知识库已软删」守卫，
  所以重复执行不会误删仍在使用的数据。

索引条目（``search_entries``）归检索模块，经 ``IndexCleanupPort`` 注入。
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import insert, text
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.enums import JobStatus, JobType
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.knowledge import JobPayloadV1
from pyknora.modules.ingestion.models import IngestJob
from pyknora.modules.ingestion.queue import TaskQueue

logger = logging.getLogger(__name__)


def _connection(tx: object) -> AsyncConnection:
    """清理执行要求 tx 是 Worker 事务单元给出的连接。

    这里不 import ``postgres.connection_for``：那个模块依赖 ``tasks``，而 ``tasks``
    又引用本模块的 ``CleanupStore``，反向 import 会形成环。
    """
    if not isinstance(tx, AsyncConnection):
        raise TypeError("真实清理装配要求 tx 是 AsyncConnection")
    return tx


# 每批删除的行数：短事务，避免大库清理长时间持锁。
CLEANUP_BATCH_SIZE = 500

_DELETE_DOCUMENT_CHUNKS = text("""
    WITH doomed AS (
        SELECT c.chunk_id FROM document_chunks c
         WHERE c.workspace_id = :workspace_id AND c.kb_id = :kb_id
           AND c.document_id = :document_id
           AND EXISTS (
               SELECT 1 FROM documents d
                WHERE d.document_id = c.document_id AND d.workspace_id = c.workspace_id
                  AND d.deleted_at IS NOT NULL)
         LIMIT :limit
    ), deleted AS (
        DELETE FROM document_chunks c USING doomed
         WHERE c.chunk_id = doomed.chunk_id
        RETURNING 1
    )
    SELECT count(*) FROM deleted
""")

_DELETE_KB_CHUNKS = text("""
    WITH doomed AS (
        SELECT c.chunk_id FROM document_chunks c
         WHERE c.workspace_id = :workspace_id AND c.kb_id = :kb_id
           AND EXISTS (
               SELECT 1 FROM knowledge_bases k
                WHERE k.kb_id = c.kb_id AND k.workspace_id = c.workspace_id
                  AND k.deleted_at IS NOT NULL)
         LIMIT :limit
    ), deleted AS (
        DELETE FROM document_chunks c USING doomed
         WHERE c.chunk_id = doomed.chunk_id
        RETURNING 1
    )
    SELECT count(*) FROM deleted
""")

_DELETE_DOCUMENT_BLOBS = text("""
    WITH doomed AS (
        SELECT b.version_id FROM source_blobs b
         WHERE b.workspace_id = :workspace_id AND b.kb_id = :kb_id
           AND b.document_id = :document_id
           AND EXISTS (
               SELECT 1 FROM documents d
                WHERE d.document_id = b.document_id AND d.workspace_id = b.workspace_id
                  AND d.deleted_at IS NOT NULL)
         LIMIT :limit
    ), deleted AS (
        DELETE FROM source_blobs b USING doomed
         WHERE b.version_id = doomed.version_id
        RETURNING 1
    )
    SELECT count(*) FROM deleted
""")

_DELETE_KB_BLOBS = text("""
    WITH doomed AS (
        SELECT b.version_id FROM source_blobs b
         WHERE b.workspace_id = :workspace_id AND b.kb_id = :kb_id
           AND EXISTS (
               SELECT 1 FROM knowledge_bases k
                WHERE k.kb_id = b.kb_id AND k.workspace_id = b.workspace_id
                  AND k.deleted_at IS NOT NULL)
         LIMIT :limit
    ), deleted AS (
        DELETE FROM source_blobs b USING doomed
         WHERE b.version_id = doomed.version_id
        RETURNING 1
    )
    SELECT count(*) FROM deleted
""")


class CleanupStore:
    """本模块存储的清理实现；``document_id=None`` 表示整库清理。"""

    async def delete_chunks(
        self,
        tx: object,
        *,
        workspace_id: uuid.UUID,
        kb_id: uuid.UUID,
        document_id: uuid.UUID | None,
        limit: int,
    ) -> int:
        statement = _DELETE_DOCUMENT_CHUNKS if document_id is not None else _DELETE_KB_CHUNKS
        parameters: dict[str, object] = {
            "workspace_id": workspace_id,
            "kb_id": kb_id,
            "limit": limit,
        }
        if document_id is not None:
            parameters["document_id"] = document_id
        result = await _connection(tx).execute(statement, parameters)
        return result.scalar_one()

    async def delete_blobs(
        self,
        tx: object,
        *,
        workspace_id: uuid.UUID,
        kb_id: uuid.UUID,
        document_id: uuid.UUID | None,
        limit: int,
    ) -> int:
        statement = _DELETE_DOCUMENT_BLOBS if document_id is not None else _DELETE_KB_BLOBS
        parameters: dict[str, object] = {
            "workspace_id": workspace_id,
            "kb_id": kb_id,
            "limit": limit,
        }
        if document_id is not None:
            parameters["document_id"] = document_id
        result = await _connection(tx).execute(statement, parameters)
        return result.scalar_one()


class CleanupScheduler:
    """``ContentMaintenance`` 的实现：登记清理任务 + 提交后投递。"""

    def __init__(self, session_factory: sessionmaker, queue: TaskQueue) -> None:
        self._session_factory = session_factory
        self._queue = queue

    async def schedule_document_cleanup(
        self,
        ctx: AuthContext,
        kb_id: uuid.UUID,
        document_id: uuid.UUID,
        tx: object | None = None,
    ) -> JobPayloadV1:
        return await self._schedule(
            ctx,
            JobType.CLEANUP_DOCUMENT,
            kb_id=kb_id,
            document_id=document_id,
            target_id=document_id,
            tx=tx,
        )

    async def schedule_kb_cleanup(
        self,
        ctx: AuthContext,
        kb_id: uuid.UUID,
        tx: object | None = None,
    ) -> JobPayloadV1:
        return await self._schedule(
            ctx,
            JobType.CLEANUP_KB,
            kb_id=kb_id,
            document_id=None,
            target_id=kb_id,
            tx=tx,
        )

    async def _schedule(
        self,
        ctx: AuthContext,
        job_type: JobType,
        *,
        kb_id: uuid.UUID,
        document_id: uuid.UUID | None,
        target_id: uuid.UUID,
        tx: object | None,
    ) -> JobPayloadV1:
        job_id = uuid.uuid4()
        payload = JobPayloadV1(
            job_id=job_id,
            job_type=job_type,
            workspace_id=ctx.workspace_id,
            kb_id=kb_id,
            document_id=document_id,
            target_id=target_id,
            expected_attempt_no=1,
            request_id=ctx.request_id,
            actor_type=ctx.actor_type,
            actor_id=ctx.actor_id,
        )
        kind = "doc" if document_id is not None else "kb"
        values = {
            "job_id": job_id,
            "workspace_id": ctx.workspace_id,
            "kb_id": kb_id,
            "job_type": job_type.value,
            "status": JobStatus.QUEUED.value,
            "expected_attempt_no": 1,
            "idempotency_key": f"cleanup-{kind}:{ctx.workspace_id}:{target_id}:{job_id}",
            "payload": payload.model_dump(mode="json"),
            "target_id": target_id,
        }
        if tx is not None:
            # 与删除同事务：软删提交，任务行一定在；软删回滚，任务行一起消失。
            await tx.execute(insert(IngestJob).values(**values))
        else:
            async with self._session_factory() as db:
                await db.execute(insert(IngestJob).values(**values))
                await db.commit()
        return payload

    async def dispatch(self, payload: JobPayloadV1) -> None:
        """提交后尽力投递；失败不抛给删除接口，交给巡检补投。"""
        try:
            await self._queue.enqueue(payload)
        except Exception:  # noqa: BLE001 - 清理是旁路，投递失败不能回滚已生效的删除
            logger.warning(
                "清理任务投递失败，等待巡检补投：job_id=%s", payload.job_id, exc_info=True
            )


__all__ = ["CLEANUP_BATCH_SIZE", "CleanupScheduler", "CleanupStore"]
