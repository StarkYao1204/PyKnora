"""真实入库运行时（装配层）：把各方实现装进 ``TaskDeps``，并提供短事务单元跑一次任务。

这里是**唯一**允许同时 import 多个业务模块实现的地方（装配层）：A 的解析/切片/
任务编排、models 的嵌入配置与 provider、retrieval 的索引写入器与分词、knowledge 的
版本状态，以及 A 自己的 Postgres adapter。A 的模块内部仍然只依赖 ``contracts``。

事务由流水线自己分段（见 ``modules/ingestion/tasks.py`` 的模块说明）：
领取即提交 → 慢活在事务外 → 写入与发布同事务 → 失败另起事务登记。
本文件只负责提供「每次 ``transaction()`` 一条连接、结束即提交」的事务单元。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.enums import JobType, ModelType
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import ChunkPolicy
from pyknora.contracts.knowledge import JobPayloadV1
from pyknora.contracts.models import EmbeddingMigrationPlan, ModelRuntime
from pyknora.modules.ingestion.assembly import DEFAULT_POLICY
from pyknora.modules.ingestion.chunk_store import ChunkStore
from pyknora.modules.ingestion.chunking import TextChunker
from pyknora.modules.ingestion.cleanup import CleanupStore
from pyknora.modules.ingestion.ocr import RapidOcrPort
from pyknora.modules.ingestion.parsing import MAX_FILE_BYTES, FileParser
from pyknora.modules.ingestion.postgres import (
    PostgresGenerationResolver,
    PostgresJobControl,
    PostgresPublisher,
    PostgresSourceBytes,
    assert_current_attempt,
    connection_for,
)
from pyknora.modules.ingestion.tasks import (
    RETRY_BASE_DELAY_SECONDS,
    TaskDeps,
    TaskOutcome,
    UnitOfWork,
)
from pyknora.modules.knowledge.versioning import KnowledgeVersionJudge, KnowledgeVersionStatus
from pyknora.modules.models.adapters.model_config import ModelConfigAdapter
from pyknora.modules.models.providers.embeddings import EmbeddingProvider
from pyknora.modules.models.providers.recognition import VisionProvider
from pyknora.modules.retrieval.adapters.index_write import PostgresIndexWriter
from pyknora.modules.retrieval.keyword import tokenize_keywords
from pyknora.settings import Settings
from pyknora.shared.db.engine import session_scope
from pyknora.worker.app import collect_handlers

# 未注入配置时的自动重试预算（不含首次执行）；与 Settings.job_max_attempts 的默认值一致。
_DEFAULT_AUTO_RETRY_BUDGET = 2


class SessionUnitOfWork:
    """``UnitOfWork`` 的真实实现：每个 ``transaction()`` 一条连接，结束即提交，异常即回滚。"""

    def __init__(self, session_factory: sessionmaker) -> None:
        self._session_factory = session_factory

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncConnection]:
        async with session_scope(self._session_factory) as session:
            yield await session.connection()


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
        chunk_store: ChunkStore | None = None,
        version_status: KnowledgeVersionStatus | None = None,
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
        # 切片正文落 document_chunks；默认接上，引用才能定位到切片而不是整篇文档。
        self._chunk_store = chunk_store or ChunkStore(session_factory)
        self._version_status = version_status or KnowledgeVersionStatus()
        self._auto_retry_budget = (
            settings.job_max_attempts - 1 if settings is not None else _DEFAULT_AUTO_RETRY_BUDGET
        )
        # 退避起始时间从配置注入；未注入配置时用编排模块的默认值。
        self._retry_base_delay = (
            settings.job_retry_base_delay_seconds
            if settings is not None
            else RETRY_BASE_DELAY_SECONDS
        )
        self._model_config = ModelConfigAdapter(session_factory, master_key, settings=settings)
        # 识别降级：OCR 用本地 RapidOCR（单例），多模态走模型配置；未配置时在识别页报明确错误。
        self._ocr = RapidOcrPort(
            backend=settings.ocr_backend if settings is not None else "rapidocr",
            min_confidence=settings.ocr_min_confidence if settings is not None else 0.0,
        )
        self._vision = VisionProvider(self._model_config.get_runtime)
        self._min_valid_chars = settings.ocr_min_valid_chars if settings is not None else 20

    def build_chunk_builder(self):
        """索引重建用的「重解析 + 切片」构建器（复用同一套解析降级配置）。"""
        from pyknora.modules.ingestion.rebuild import FileChunkBuilder

        return FileChunkBuilder(
            self._session_factory,
            FileParser(
                self._max_upload_bytes,
                ocr=self._ocr,
                vision=self._vision,
                min_valid_chars=self._min_valid_chars,
            ),
        )

    def _embedding_provider(self) -> EmbeddingProvider:
        """真实 provider 读库里的生效配置（没有则回落环境变量）；装配层负责把字符串型号转成枚举。"""

        async def get_runtime(
            workspace_id: UUID,
            kind: str,
            migration_plan: EmbeddingMigrationPlan | None = None,
        ) -> ModelRuntime:
            return await self._model_config.get_runtime(
                workspace_id, ModelType(kind), migration_plan
            )

        return EmbeddingProvider(get_runtime)

    def build_deps(self, payload: JobPayloadV1) -> TaskDeps:
        """所有零件注入真实实现；事务由 ``run`` 传入的事务单元按段提供。"""
        ctx = AuthContext(
            request_id=payload.request_id,
            actor_type=payload.actor_type,
            actor_id=payload.actor_id,
            workspace_id=payload.workspace_id,
        )
        return TaskDeps(
            ctx=ctx,
            parser=FileParser(
                self._max_upload_bytes,
                ocr=self._ocr,
                vision=self._vision,
                min_valid_chars=self._min_valid_chars,
            ),
            chunker=TextChunker(),
            policy=self._policy,
            model_provider=self._embedding_provider(),
            index_writer=PostgresIndexWriter(connection_for, assert_current_attempt),
            job_control=PostgresJobControl(),
            generation_resolver=PostgresGenerationResolver(),
            source_bytes=PostgresSourceBytes(),
            tokenize=self._tokenize,
            version_status=self._version_status,
            auto_retry_budget=self._auto_retry_budget,
            retry_base_delay=self._retry_base_delay,
            version_judge=KnowledgeVersionJudge(),
            publisher=PostgresPublisher(),
            chunk_store=self._chunk_store,
            cleanup_store=CleanupStore(),
            index_cleanup=PostgresIndexWriter(connection_for, assert_current_attempt),
        )

    async def _active_policy(self, payload: JobPayloadV1) -> ChunkPolicy:
        """新上传使用当前生效代次的切片配置；没有代次时回落到默认策略。"""
        if payload.kb_id is None:
            return self._policy
        try:
            async with self._session_factory() as db:
                fingerprint = await db.scalar(
                    text(
                        "SELECT config_fingerprint FROM index_generations "
                        "WHERE workspace_id = :ws AND kb_id = :kb AND status = 'ACTIVE' "
                        "LIMIT 1"
                    ),
                    {"ws": payload.workspace_id, "kb": payload.kb_id},
                )
        except Exception:  # noqa: BLE001 - 局部测试库可能没有代次表
            fingerprint = None
        if not isinstance(fingerprint, dict):
            return self._policy
        return ChunkPolicy(
            chunk_size=int(fingerprint.get("chunk_size", self._policy.chunk_size)),
            chunk_overlap=int(fingerprint.get("chunk_overlap", self._policy.chunk_overlap)),
            strategy=self._policy.strategy,
            max_chars=int(fingerprint.get("chunk_max_chars", self._policy.max_chars) or 0),
        )

    async def run(self, payload: JobPayloadV1) -> TaskOutcome:
        """跑一次入库任务；结论里的 ``retry_scheduled`` / ``next_payload`` 交给投递方处理。"""
        handler = collect_handlers().get(payload.job_type.value)
        if handler is None:
            raise LookupError(f"没有注册任务处理器：{payload.job_type.value}")
        unit_of_work: UnitOfWork = SessionUnitOfWork(self._session_factory)
        deps = self.build_deps(payload)
        if payload.job_type is JobType.INGEST_FILE:
            deps = replace(deps, policy=await self._active_policy(payload))
        return await handler(payload, deps, unit_of_work)
