"""索引迁移的装配层（D8）：登记计划与任务、投递、执行。

只有装配层可以同时 import 检索、入库与模型三个模块的实现：
- 检索：迁移服务、代次构建、索引写入器；
- 入库：切片读取、任务表与任务状态；
- 模型：目标 Embedding 运行凭据（经 ``ModelConfigPort`` 注入）。
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.enums import (
    EmbeddingMigrationStatus,
    GenerationStatus,
    JobStatus,
    JobType,
)
from pyknora.contracts.errors import DomainError, ErrorCode
from pyknora.contracts.identity import AuthContext, AuthzPort
from pyknora.contracts.knowledge import JobPayloadV1
from pyknora.contracts.models import ModelProviderPort
from pyknora.contracts.retrieval import EmbeddingMigrationView
from pyknora.modules.ingestion.chunk_store import ChunkStore
from pyknora.modules.ingestion.models import IngestJob
from pyknora.modules.ingestion.postgres import (
    PostgresJobControl,
    assert_current_attempt,
    connection_for,
)
from pyknora.modules.ingestion.queue import TaskQueue
from pyknora.modules.models.adapters.model_config import ModelConfigAdapter
from pyknora.modules.retrieval.adapters.index_write import PostgresIndexWriter
from pyknora.modules.retrieval.generation_build import GenerationBuildService
from pyknora.modules.retrieval.keyword import tokenize_keywords
from pyknora.modules.retrieval.migration import EmbeddingMigrationService, MigrationOutcome
from pyknora.modules.retrieval.models import EmbeddingMigration, IndexGeneration
from pyknora.modules.retrieval.repository import indexed_chunk_ids

logger = logging.getLogger(__name__)


async def fail_plan_candidate(db, plan_id: uuid.UUID) -> None:
    """计划失败时把它的候选代次一并置为失败。

    否则候选代次会一直挂在 BUILDING：下一个不同参数的重建会被它挡住
    （「该知识库已有其他构建中的索引代次」），而没有任何入口能把它收掉。
    """
    to_generation_id = await db.scalar(
        select(EmbeddingMigration.to_generation_id).where(EmbeddingMigration.plan_id == plan_id)
    )
    if to_generation_id is None:
        return
    await db.execute(
        update(IndexGeneration)
        .where(
            IndexGeneration.id == to_generation_id,
            IndexGeneration.status == GenerationStatus.BUILDING,
        )
        .values(status=GenerationStatus.FAILED)
    )


class EmbeddingMigrationRuntime:
    def __init__(
        self,
        session_factory: sessionmaker,
        *,
        model_config: ModelConfigAdapter,
        authz: AuthzPort,
        chunk_store: ChunkStore,
        embedder: ModelProviderPort,
        queue: TaskQueue,
    ) -> None:
        self._session_factory = session_factory
        self._queue = queue
        writer = PostgresIndexWriter(connection_for, assert_current_attempt)

        async def chunk_lister(workspace_id: uuid.UUID, kb_id: uuid.UUID):
            # 只重嵌入当前生效代次实际索引着的切片：退役代次的切片正文仍保留，不能算进来。
            chunks = await chunk_store.list_active_chunks(workspace_id, kb_id)
            async with session_factory() as db:
                indexed = await indexed_chunk_ids(await db.connection(), workspace_id, kb_id)
            return [chunk for chunk in chunks if chunk.ref.chunk_id in indexed]

        self._service = EmbeddingMigrationService(
            session_factory,
            authz,
            model_config,
            chunk_lister=chunk_lister,
            embedder=embedder,
            tokenize=tokenize_keywords,
            writer=writer,
            job_control=PostgresJobControl(),
            generation_build=GenerationBuildService(connection_for, authz, writer),
        )

    async def start(
        self, ctx: AuthContext, kb_id: uuid.UUID, to_config_id: uuid.UUID
    ) -> EmbeddingMigrationView:
        job_id = uuid.uuid4()
        async with self._session_factory() as db:
            connection = await db.connection()
            payload, view, reused = await self._service.prepare(
                ctx, kb_id, to_config_id, job_id, connection
            )
            if not reused:
                db.add(
                    IngestJob(
                        job_id=payload.job_id,
                        workspace_id=payload.workspace_id,
                        kb_id=kb_id,
                        job_type=JobType.MIGRATE_EMBEDDING.value,
                        status=JobStatus.QUEUED.value,
                        expected_attempt_no=1,
                        idempotency_key=(
                            f"migrate:{payload.workspace_id}:{payload.target_id}:{payload.job_id}"
                        ),
                        payload=payload.model_dump(mode="json"),
                        target_id=payload.target_id,
                    )
                )
            await db.commit()
        if not reused:
            try:
                await self._queue.enqueue(payload)
            except Exception as exc:  # noqa: BLE001 - 投递失败要回写任务与计划
                logger.warning("embedding_migration_dispatch_failed", exc_info=True)
                await self._mark_dispatch_failed(payload, str(exc))
                raise DomainError(
                    ErrorCode.QUEUE_UNAVAILABLE, "任务队列暂不可用，请稍后重试。", retryable=True
                ) from exc
        return view

    async def get(self, ctx: AuthContext, plan_id: uuid.UUID) -> EmbeddingMigrationView:
        return await self._service.get(ctx, plan_id)

    async def run(self, payload: JobPayloadV1) -> MigrationOutcome:
        return await self._service.run(payload)

    async def _mark_dispatch_failed(self, payload: JobPayloadV1, reason: str) -> None:
        now = datetime.now(UTC)
        async with self._session_factory() as db:
            await db.execute(
                update(IngestJob)
                .where(IngestJob.job_id == payload.job_id)
                .values(
                    status=JobStatus.FAILED.value,
                    last_error_class="QUEUE_UNAVAILABLE",
                    finished_at=now,
                    updated_at=now,
                )
            )
            await db.execute(
                update(EmbeddingMigration)
                .where(EmbeddingMigration.plan_id == payload.target_id)
                .values(
                    status=EmbeddingMigrationStatus.FAILED,
                    error_reason=f"任务投递失败：{reason}"[:2000],
                    finished_at=now,
                    updated_at=now,
                )
            )
            await fail_plan_candidate(db, payload.target_id)
            await db.commit()
