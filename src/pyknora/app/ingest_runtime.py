"""真实入库运行时（装配层）：把各方实现装进 ``TaskDeps`` 并跑一次任务。

这里是**唯一**允许同时 import 多个业务模块实现的地方（装配层）：A 的解析/切片/
任务编排、models 的嵌入配置与 provider、retrieval 的索引写入器与分词、以及 A 自己的
Postgres adapter。A 的模块内部仍然只依赖 ``contracts``，不反向依赖别人实现。

事务：一个 ``session_scope`` 贯穿全流程；失败时整批回滚，再用**新事务**单独登记
FAILED 状态（否则「任务失败」这个事实也会随业务回滚一起消失）。
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.orm import sessionmaker

from pyknora.contracts.enums import JobStatus, ModelType
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import ChunkPolicy
from pyknora.contracts.knowledge import JobPayloadV1
from pyknora.contracts.models import EmbeddingMigrationPlan, ModelRuntime
from pyknora.modules.ingestion.assembly import DEFAULT_POLICY
from pyknora.modules.ingestion.chunking import TextChunker
from pyknora.modules.ingestion.parsing import MAX_FILE_BYTES, FileParser
from pyknora.modules.ingestion.postgres import (
    PostgresGenerationResolver,
    PostgresJobControl,
    PostgresPublisher,
    PostgresSourceBytes,
    assert_current_attempt,
    connection_for,
)
from pyknora.modules.ingestion.tasks import TaskDeps, TaskOutcome
from pyknora.modules.knowledge.versioning import KnowledgeVersionJudge
from pyknora.modules.models.adapters.model_config import ModelConfigAdapter
from pyknora.modules.models.providers.embeddings import EmbeddingProvider
from pyknora.modules.retrieval.adapters.index_write import PostgresIndexWriter
from pyknora.modules.retrieval.keyword import tokenize_keywords
from pyknora.settings import Settings
from pyknora.shared.db.engine import session_scope
from pyknora.worker.app import collect_handlers


class _IngestFailed(Exception):
    """把流水线内部的 FAILED 结论带出主事务，触发回滚。"""

    def __init__(self, outcome: TaskOutcome) -> None:
        super().__init__(outcome.reason or "入库任务失败")
        self.outcome = outcome


class IngestionRuntime:
    """生产装配：由 ``Container`` 持有，``await container.ingestion.run(payload)`` 即可执行。"""

    def __init__(
        self,
        session_factory: sessionmaker,
        master_key: bytes,
        *,
        settings: Settings | None = None,
        tokenize: Any = None,
        policy: ChunkPolicy | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._tokenize = tokenize or tokenize_keywords
        self._policy = policy or DEFAULT_POLICY
        # 单文件上限从配置注入（.env 的 MAX_UPLOAD_BYTES），不在 parsing 里硬编码，
        # 避免「接口按新值放行、parser 按老值拒绝」的两处漂移。
        # settings 为 None 时（仅测试装配）退回 parsing 的默认 30MB。
        self._max_upload_bytes = (
            settings.max_upload_bytes if settings is not None else MAX_FILE_BYTES
        )
        self._model_config = ModelConfigAdapter(session_factory, master_key, settings=settings)

    def _embedding_provider(self) -> EmbeddingProvider:
        """真实 provider 读库里的生效 Mock 配置；装配层负责把字符串型号转成枚举。"""

        async def get_runtime(
            workspace_id: UUID,
            kind: str,
            migration_plan: EmbeddingMigrationPlan | None = None,
        ) -> ModelRuntime:
            return await self._model_config.get_runtime(
                workspace_id, ModelType(kind), migration_plan
            )

        return EmbeddingProvider(get_runtime)

    def build_deps(self, payload: JobPayloadV1, connection: Any) -> TaskDeps:
        """所有零件注入真实实现；``connection`` 即贯穿全流程的 tx。"""
        ctx = AuthContext(
            request_id=payload.request_id,
            actor_type=payload.actor_type,
            actor_id=payload.actor_id,
            workspace_id=payload.workspace_id,
        )
        return TaskDeps(
            ctx=ctx,
            parser=FileParser(self._max_upload_bytes),
            chunker=TextChunker(),
            policy=self._policy,
            model_provider=self._embedding_provider(),
            index_writer=PostgresIndexWriter(connection_for, assert_current_attempt),
            job_control=PostgresJobControl(),
            generation_resolver=PostgresGenerationResolver(),
            source_bytes=PostgresSourceBytes(),
            tokenize=self._tokenize,
            version_judge=KnowledgeVersionJudge(),
            publisher=PostgresPublisher(),
        )

    async def run(self, payload: JobPayloadV1) -> TaskOutcome:
        """跑一次入库任务：成功整体提交；失败回滚业务数据，另起事务登记 FAILED。"""
        handler = collect_handlers().get(payload.job_type.value)
        if handler is None:
            raise LookupError(f"没有注册任务处理器：{payload.job_type.value}")
        try:
            async with session_scope(self._session_factory) as session:
                connection = await session.connection()
                deps = self.build_deps(payload, connection)
                outcome = await handler(payload, deps, connection)
                if outcome.status is JobStatus.FAILED:
                    raise _IngestFailed(outcome)
                return outcome
        except _IngestFailed as exc:
            await self._record_failure(payload, exc.outcome)
            return exc.outcome

    async def _record_failure(self, payload: JobPayloadV1, outcome: TaskOutcome) -> None:
        """主事务已回滚，用独立事务只写任务状态，保证失败可观测。"""
        async with session_scope(self._session_factory) as session:
            connection = await session.connection()
            await PostgresJobControl().record_failure(payload, outcome.reason, connection)
