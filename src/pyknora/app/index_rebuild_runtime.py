"""索引重建的装配层：登记计划与任务、投递、执行。

只有装配层可以同时 import 检索、入库与模型三个模块的实现：
- 检索：重建服务、代次构建、索引写入器；
- 入库：解析/切片构建器、切片写入、任务表与任务状态；
- 模型：目标 Embedding 运行凭据与配置切换。
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import update
from sqlalchemy.orm import sessionmaker

from pyknora.app.migration_runtime import fail_plan_candidate
from pyknora.contracts.enums import EmbeddingMigrationStatus, JobStatus, JobType
from pyknora.contracts.errors import DomainError, ErrorCode
from pyknora.contracts.identity import AuthContext, AuthzPort
from pyknora.contracts.knowledge import JobPayloadV1
from pyknora.contracts.models import ModelProviderPort
from pyknora.contracts.retrieval import IndexBuildSettings, IndexRebuildPlan
from pyknora.modules.ingestion.chunk_store import ChunkStore
from pyknora.modules.ingestion.models import IngestJob
from pyknora.modules.ingestion.postgres import (
    PostgresJobControl,
    assert_current_attempt,
    connection_for,
)
from pyknora.modules.ingestion.queue import TaskQueue
from pyknora.modules.ingestion.rebuild import FileChunkBuilder
from pyknora.modules.models.adapters.model_config import ModelConfigAdapter
from pyknora.modules.retrieval.adapters.index_write import PostgresIndexWriter
from pyknora.modules.retrieval.generation_build import GenerationBuildService
from pyknora.modules.retrieval.index_rebuild import IndexRebuildService, RebuildOutcome
from pyknora.modules.retrieval.keyword import tokenize_keywords
from pyknora.modules.retrieval.models import EmbeddingMigration

logger = logging.getLogger(__name__)


class IndexRebuildRuntime:
    def __init__(
        self,
        session_factory: sessionmaker,
        *,
        model_config: ModelConfigAdapter,
        authz: AuthzPort,
        chunk_store: ChunkStore,
        chunk_builder: FileChunkBuilder,
        embedder: ModelProviderPort,
        queue: TaskQueue,
    ) -> None:
        self._session_factory = session_factory
        self._queue = queue
        writer = PostgresIndexWriter(connection_for, assert_current_attempt)
        self._service = IndexRebuildService(
            session_factory,
            authz,
            model_config,
            builder=chunk_builder,
            embedder=embedder,
            tokenize=tokenize_keywords,
            writer=writer,
            chunk_writer=chunk_store.save,
            job_control=PostgresJobControl(),
            generation_build=GenerationBuildService(connection_for, authz, writer),
        )

    async def start(
        self, ctx: AuthContext, kb_id: uuid.UUID, settings: IndexBuildSettings
    ) -> IndexRebuildPlan:
        job_id = uuid.uuid4()
        async with self._session_factory() as db:
            connection = await db.connection()
            payload, view, reused = await self._service.prepare(
                ctx, kb_id, settings, job_id, connection
            )
            if not reused:
                db.add(
                    IngestJob(
                        job_id=payload.job_id,
                        workspace_id=payload.workspace_id,
                        kb_id=kb_id,
                        job_type=JobType.REBUILD_INDEX.value,
                        status=JobStatus.QUEUED.value,
                        expected_attempt_no=1,
                        idempotency_key=(
                            f"rebuild:{payload.workspace_id}:{payload.target_id}:{payload.job_id}"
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
                logger.warning("index_rebuild_dispatch_failed", exc_info=True)
                await self._mark_dispatch_failed(payload, str(exc))
                raise DomainError(
                    ErrorCode.QUEUE_UNAVAILABLE, "任务队列暂不可用，请稍后重试。", retryable=True
                ) from exc
        return view

    async def get(self, ctx: AuthContext, plan_id: uuid.UUID) -> IndexRebuildPlan:
        return await self._service.get(ctx, plan_id)

    async def run(self, payload: JobPayloadV1) -> RebuildOutcome:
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
