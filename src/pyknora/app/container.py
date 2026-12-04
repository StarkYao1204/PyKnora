"""端口实现注入（真实/Fake）。

阶段 1 只装配基础设施；业务端口由后续任务注入。开发模式可装 Fake，生产模式
启动时核验真实配置，缺配置直接拒绝启动。
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Uuid, column, select, table
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.app.audit import BestEffortAudit
from pyknora.app.index_rebuild_runtime import IndexRebuildRuntime
from pyknora.app.ingest_runtime import IngestionRuntime
from pyknora.app.migration_runtime import EmbeddingMigrationRuntime
from pyknora.contracts.enums import GrantLevel, JobType, ModelType
from pyknora.contracts.errors import DomainError, ErrorCode
from pyknora.contracts.identity import AuthContext, AuthzPort
from pyknora.contracts.knowledge import SourceLocator, SourceRef
from pyknora.contracts.models import ModelConfigPort
from pyknora.contracts.retrieval import (
    ConfigFingerprint,
    Evidence,
    GenerationRef,
    RetrievalQuerySettings,
)
from pyknora.contracts.runtime import AuditPort, ExecutionBudget, RunPort
from pyknora.modules.identity.accounts.rate_limit import LoginRateLimiter
from pyknora.modules.identity.accounts.registration import RegistrationService
from pyknora.modules.identity.accounts.service import IdentityService
from pyknora.modules.identity.adapters.authz import AuthzAdapter
from pyknora.modules.identity.tenancy.service import TenancyService
from pyknora.modules.ingestion.chunk_store import ChunkStore
from pyknora.modules.ingestion.cleanup import CleanupScheduler
from pyknora.modules.ingestion.maintenance import JobMaintenance
from pyknora.modules.ingestion.models import SourceBlob
from pyknora.modules.ingestion.queue import CeleryQueue, InlineQueue, TaskQueue
from pyknora.modules.knowledge.content_reader import ContentReaderAdapter
from pyknora.modules.knowledge.scope import KnowledgeScopeAdapter
from pyknora.modules.knowledge.service import DocumentService, KnowledgeService
from pyknora.modules.knowledge.versioning import (
    KnowledgePublisher,
    KnowledgeVersionJudge,
    KnowledgeVersionStatus,
)
from pyknora.modules.models.adapters.model_config import ModelConfigAdapter
from pyknora.modules.models.config.service import ModelConfigService
from pyknora.modules.models.providers.chat import ChatProvider
from pyknora.modules.models.providers.embeddings import EmbeddingProvider
from pyknora.modules.models.providers.rerank import RerankProvider
from pyknora.modules.qa import repository as qa_repository
from pyknora.modules.retrieval.adapters.retrieval import PostgresRecall
from pyknora.modules.retrieval.fusion import SourceKey
from pyknora.modules.retrieval.repository import ensure_active_generation
from pyknora.modules.retrieval.service import (
    Excerpt,
    RetrievalOutcome,
    RetrievalService,
    RetrievalTrace,
)
from pyknora.modules.retrieval.settings_service import RetrievalSettingsService
from pyknora.modules.runtime.adapters.run import RunAdapter
from pyknora.modules.runtime.service import RuntimeControlService
from pyknora.settings import Settings
from pyknora.shared.db.engine import make_engine, make_session_factory
from pyknora.shared.security.envelope import derive_master_key

# 开发环境主密钥缺失时的固定兜底，仅用于本地启动；生产由 _verify 强制非空。
_DEV_MASTER_KEY = "dev-insecure-master-key-not-for-production"

logger = logging.getLogger(__name__)


@dataclass
class Container:
    settings: Settings
    engine: AsyncEngine
    session_factory: sessionmaker[AsyncSession]
    authz: AuthzPort
    model_config: ModelConfigPort
    run: RunPort
    audit: AuditPort
    identity: IdentityService
    tenancy: TenancyService
    model_config_service: ModelConfigService
    runtime_control: RuntimeControlService
    knowledge: KnowledgeService
    documents: DocumentService
    content_reader: ContentReaderAdapter
    version_judge: KnowledgeVersionJudge
    publisher: KnowledgePublisher
    embedding_provider: EmbeddingProvider
    chat_provider: ChatProvider
    rerank_provider: RerankProvider
    ingestion: IngestionRuntime
    # 任务投递端口：celery（生产）或 inline（测试 / 本地开发），由 INGEST_QUEUE 显式决定。
    ingestion_queue: TaskQueue
    # 文档版本状态的写入口（入库流水线驱动；表归 knowledge 模块）。
    version_status: KnowledgeVersionStatus
    # 任务巡检与手动重试。
    job_maintenance: JobMaintenance
    # 自助注册、验证码建管理员、审核。
    registration: RegistrationService
    # 库存在性校验端口（KnowledgeScopePort 实现）。
    kb_scope: KnowledgeScopeAdapter
    # 换 Embedding 配置的索引迁移（D8）。
    embedding_migration: EmbeddingMigrationRuntime
    # 索引期参数变化的完整重建（重解析/切片/嵌入并切换代次）。
    index_rebuild: IndexRebuildRuntime
    # 工作区检索参数（查询期 + 索引期）。
    retrieval_settings: RetrievalSettingsService

    async def authorized_search(
        self,
        ctx: AuthContext,
        kb_ids: list[uuid.UUID],
        query: str,
        *,
        top_k: int = 10,
        min_score: float | None = None,
        rrf_min_score: float | None = None,
        mode: str = "hybrid",
    ) -> list[Evidence]:
        """跨模块复用的授权混合检索（供 qa/api 使用），只返回证据。"""
        outcome = await self.authorized_search_with_trace(
            ctx,
            kb_ids,
            query,
            top_k=top_k,
            min_score=min_score,
            rrf_min_score=rrf_min_score,
            mode=mode,
        )
        return outcome.evidence

    async def authorized_search_with_trace(
        self,
        ctx: AuthContext,
        kb_ids: list[uuid.UUID],
        query: str,
        *,
        top_k: int = 10,
        min_score: float | None = None,
        rrf_min_score: float | None = None,
        mode: str = "hybrid",
        settings: RetrievalQuerySettings | None = None,
        rewrite: Any = None,
    ) -> RetrievalOutcome:
        """授权混合检索的完整结果，附带融合与精排的诊断信息。"""
        scope = await self.authz.require_kbs(ctx, kb_ids, GrantLevel.READ)
        active_scope = await self.content_reader.active_scope(scope, tx=None)
        runtime_settings = self.settings
        query_settings = settings or RetrievalQuerySettings(
            top_k=top_k,
            candidate_pool=runtime_settings.retrieval_candidate_pool,
            rrf_k=runtime_settings.retrieval_rrf_k,
            min_score=(runtime_settings.retrieval_min_score if min_score is None else min_score),
            rrf_min_score=(
                runtime_settings.retrieval_rrf_min_score if rrf_min_score is None else rrf_min_score
            ),
            rerank_top_n=runtime_settings.retrieval_rerank_top_n,
            rerank_relative_floor=runtime_settings.retrieval_rerank_relative_floor,
        )
        if not active_scope.active_version_ids:
            return RetrievalOutcome(
                evidence=[],
                trace=RetrievalTrace(
                    mode="RRF_ONLY",
                    degraded_reason="NO_SCOPE",
                    rrf_candidates=0,
                    rerank_candidates=0,
                    evidence_count=0,
                    elapsed_ms=0.0,
                ),
            )

        async def embed_query(active, q: str, budget: ExecutionBudget):
            del budget
            return await self.embedding_provider.embed_texts(active.scope.context, [q])

        async def active_versions_for(active):
            docs = table(
                "documents",
                column("workspace_id", Uuid),
                column("kb_id", Uuid),
                column("document_id", Uuid),
                column("active_version_id", Uuid),
                column("owner_user_id", Uuid),
                column("deleted_at"),
            )
            conditions = [
                docs.c.workspace_id == active.scope.context.workspace_id,
                docs.c.kb_id.in_(active.scope.kb_ids),
                docs.c.deleted_at.is_(None),
                docs.c.active_version_id.is_not(None),
            ]
            if not active.scope.context.is_admin:
                # 归属过滤：普通用户只检索自己上传的文档（与 ContentReader.active_scope 同口径）。
                conditions.append(docs.c.owner_user_id == active.scope.context.actor_id)
            return select(
                docs.c.workspace_id,
                docs.c.kb_id,
                docs.c.document_id,
                docs.c.active_version_id.label("version_id"),
            ).where(*conditions)

        async def read_excerpt(active, source: SourceKey) -> Excerpt | None:
            ref = SourceRef(**source._asdict())
            try:
                ex = await self.content_reader.get_excerpt(active.scope.context, ref)
            except Exception:
                return None
            return Excerpt(
                source=source,
                text=ex.text,
                title=ex.title,
                locator=ex.locator or SourceLocator(kind="SECTION", section_path=[ex.title]),
            )

        async with self.session_factory() as db:
            conn = await db.connection()
            recall = PostgresRecall(
                conn,
                active_versions_for,
                candidate_limit=max(top_k * 2, query_settings.candidate_pool),
                vector_only=(mode == "vector"),
            )
            service = RetrievalService(
                embed_query,
                recall,
                read_excerpt,
                limit=top_k,
                rerank=self.rerank_provider,
                rrf_k=query_settings.rrf_k,
                candidate_pool=query_settings.candidate_pool,
                rerank_top_n=query_settings.rerank_top_n,
                # 检索预算与 HTTP 客户端超时取小者，避免「配了 30 秒实际只有 3 秒」的错觉
                rerank_timeout_s=min(
                    runtime_settings.retrieval_rerank_timeout_ms, runtime_settings.rerank_timeout_ms
                )
                / 1000.0,
                min_score=query_settings.min_score,
                rrf_min_score=query_settings.rrf_min_score,
                rerank_relative_floor=query_settings.rerank_relative_floor,
                vector_weight=query_settings.vector_weight,
                keyword_weight=query_settings.keyword_weight,
                rerank_enabled=query_settings.rerank_enabled,
                rewrite=rewrite,
            )
            budget = ExecutionBudget(
                deadline_at=datetime.now(UTC) + timedelta(seconds=30),
                remaining_steps=10,
                remaining_tokens=4000,
                remaining_calls=10,
            )
            return await service.search(active_scope, query, budget)

    async def recover_interrupted_runs(self) -> dict[str, int]:
        """启动崩溃恢复：把遗留 RUNNING 收敛为 FAILED（Q17 A，单实例口径）。

        分步容错：局部测试库可能只建了部分表，缺表时跳过该步，不影响启动。
        """
        stats = {"runs": 0, "messages": 0}
        try:
            stats["runs"] = await self.runtime_control.recover_stale_runs()
        except Exception:  # noqa: BLE001 - 恢复是旁路
            logger.debug("运行表恢复跳过", exc_info=True)
        try:
            async with self.session_factory() as db:
                stats["messages"] = await qa_repository.fail_running_messages(db)
                await db.commit()
        except Exception:  # noqa: BLE001 - 恢复是旁路
            logger.debug("问答消息恢复跳过", exc_info=True)
        return stats

    async def rewrite_query(
        self, ctx: AuthContext, query: str, history: list[tuple[str, str]]
    ) -> str:
        """可选查询改写：失败由检索服务回退原查询；这里只负责一次受控模型调用。"""
        history_block = ""
        if history:
            history_block = (
                "此前对话：\n"
                + "\n".join(f"{role}：{content}" for role, content in history[-6:])
                + "\n\n"
            )
        answer, _ = await self.chat_provider.generate_answer(
            ctx,
            system_prompt=(
                "你是检索查询改写器。把用户问题改写成适合知识库检索的简短查询，"
                "只输出改写后的查询本身，不要解释、不要引号、不要换行。"
            ),
            user_prompt=f"{history_block}用户问题：{query}",
        )
        first_line = answer.strip().splitlines()[0] if answer.strip() else query
        return first_line.strip().strip('"“”')[:300] or query

    async def ensure_default_generation(self, ctx: AuthContext, kb_id: uuid.UUID) -> uuid.UUID:
        """保证知识库有生效索引代次（首次上传时自动创建 G1），返回其 ID。

        并发安全：创建由检索模块的 ``ensure_active_generation`` 用「每库唯一生效代次」的唯一索引仲裁，
        多个请求同时首次上传时后到者直接读到先到者的结果。
        读不到 Embedding 配置时给出明确错误，不再静默伪造配置 ID 写进代次指纹。
        """
        try:
            runtime = await self.model_config.get_runtime(
                ctx.workspace_id, ModelType.EMBEDDING, None
            )
        except DomainError as exc:
            raise DomainError(
                ErrorCode.NOT_FOUND,
                "该工作区尚未配置 Embedding 模型：请先在模型配置中添加并启用，或通过环境变量配置。",
            ) from exc
        index_settings = (await self.retrieval_settings.get(ctx.workspace_id)).index
        embedding_config_id = index_settings.embedding_config_id or runtime.model_config_id
        raw_fp = (
            f"g1:{ctx.workspace_id}:{kb_id}:{embedding_config_id}:"
            f"{index_settings.chunk_size}:{index_settings.chunk_overlap}:"
            f"{index_settings.max_chars}:{index_settings.preprocessing_version}"
        )
        fingerprint = ConfigFingerprint(
            chunk_size=index_settings.chunk_size,
            chunk_overlap=index_settings.chunk_overlap,
            chunk_max_chars=index_settings.max_chars,
            embedding_config_id=embedding_config_id,
            preprocessing_version=index_settings.preprocessing_version,
            fingerprint_sha256=hashlib.sha256(raw_fp.encode()).hexdigest(),
        )
        async with self.session_factory() as db:
            connection = await db.connection()
            generation_id = await ensure_active_generation(
                connection,
                GenerationRef(
                    workspace_id=ctx.workspace_id, kb_id=kb_id, generation_id=uuid.uuid4()
                ),
                fingerprint,
            )
            await db.commit()
        return generation_id


def _verify_production_settings(settings: Settings) -> None:
    """生产启动前拒绝不安全或不完整的配置。"""
    problems: list[str] = []
    if not settings.master_key:
        problems.append("MASTER_KEY 未配置（A-03 改为只读挂载路径读取）")
    if "localhost" in settings.database_url or "127.0.0.1" in settings.database_url:
        problems.append("DATABASE_URL 仍指向本机")
    if not settings.session_cookie_secure:
        problems.append("SESSION_COOKIE_SECURE 必须为 true")
    if not settings.session_cookie_name.startswith("__Host-"):
        problems.append("SESSION_COOKIE_NAME 必须以 __Host- 开头")
    if problems:
        raise RuntimeError("生产配置核验失败：" + "；".join(problems))


class _InlineDispatcher:
    """内联模式的分发壳：入库走 IngestionRuntime，迁移走迁移运行时。

    队列在迁移运行时之前构建，所以两个目标在容器装配完成后回填。
    """

    def __init__(self) -> None:
        self.ingestion: IngestionRuntime | None = None
        self.migration: EmbeddingMigrationRuntime | None = None
        self.rebuild: IndexRebuildRuntime | None = None

    async def run(self, payload: object) -> object:
        if getattr(payload, "job_type", None) is JobType.MIGRATE_EMBEDDING:
            if self.migration is None:
                raise RuntimeError("迁移运行时尚未装配")
            return await self.migration.run(payload)  # type: ignore[arg-type]
        if getattr(payload, "job_type", None) is JobType.REBUILD_INDEX:
            if self.rebuild is None:
                raise RuntimeError("索引重建运行时尚未装配")
            return await self.rebuild.run(payload)  # type: ignore[arg-type]
        if self.ingestion is None:
            raise RuntimeError("入库运行时尚未装配")
        return await self.ingestion.run(payload)  # type: ignore[arg-type]


def build_queue(
    settings: Settings, ingestion: IngestionRuntime, *, celery_app: Any | None = None
) -> TaskQueue:
    """按配置接队列；模式只有两种，拼错在 Settings 校验阶段就会失败。

    celery：API 只投递，由常驻 Worker 执行；inline：投递即在当前进程内执行完（测试 / 本地开发）。
    Celery 客户端按需创建，inline 模式下进程里根本不会 import celery。
    """
    if settings.ingest_queue == "celery":
        if celery_app is None:
            from pyknora.app.celery_app import create_celery_app

            celery_app = create_celery_app(settings)
        return CeleryQueue(celery_app)
    return InlineQueue(ingestion)


def build_container(settings: Settings, *, celery_app: Any | None = None) -> Container:
    if settings.app_env == "production":
        _verify_production_settings(settings)
    engine = make_engine(settings)
    session_factory = make_session_factory(engine)
    master_key_raw = settings.master_key or (
        _DEV_MASTER_KEY if settings.app_env != "production" else ""
    )
    master_key = derive_master_key(master_key_raw)
    # 运行记录与审计：RunPort 落库，审计写入器尽力而为（失败只记日志）。
    run_port = RunAdapter(session_factory)
    audit = BestEffortAudit(run_port)
    # 库存在性校验（knowledge 模块实现），鉴权前注入 identity 的适配器。
    kb_scope = KnowledgeScopeAdapter(session_factory)
    authz = AuthzAdapter(session_factory, kb_scope=kb_scope, audit=audit)
    model_config = ModelConfigAdapter(session_factory, master_key, settings=settings)
    # 切片正文存储：Worker 写入；引用读取时按 chunk_id 精确取回切片与定位。
    chunk_store = ChunkStore(session_factory)
    version_status = KnowledgeVersionStatus()
    ingestion = IngestionRuntime(
        session_factory,
        master_key,
        settings=settings,
        chunk_store=chunk_store,
        version_status=version_status,
    )
    identity = IdentityService(session_factory, settings.session_ttl_seconds, audit=audit)
    chat_provider = ChatProvider(
        model_config.get_runtime, default_temperature=settings.chat_temperature
    )
    # 删除清理：先建队列，再加调度器；删除接口在事务内登记任务、提交后投递。
    inline_dispatcher = _InlineDispatcher()
    ingestion_queue = build_queue(settings, inline_dispatcher, celery_app=celery_app)  # type: ignore[arg-type]
    cleanup = CleanupScheduler(session_factory, ingestion_queue)
    embedding_migration = EmbeddingMigrationRuntime(
        session_factory,
        model_config=model_config,
        authz=authz,
        chunk_store=chunk_store,
        embedder=ingestion._embedding_provider(),
        queue=ingestion_queue,
    )
    index_rebuild = IndexRebuildRuntime(
        session_factory,
        model_config=model_config,
        authz=authz,
        chunk_store=chunk_store,
        chunk_builder=ingestion.build_chunk_builder(),
        embedder=ingestion._embedding_provider(),
        queue=ingestion_queue,
    )
    # 回填内联分发目标：此后 inline 模式可执行入库、迁移与重建三类任务。
    inline_dispatcher.ingestion = ingestion
    inline_dispatcher.migration = embedding_migration
    inline_dispatcher.rebuild = index_rebuild

    async def _read_version_text(workspace_id: uuid.UUID, version_id: uuid.UUID) -> str:
        """整篇原文：只在切片缺失时（切片存储上线前入库的历史数据）兜底。"""
        async with session_factory() as db:
            blob = await db.get(SourceBlob, version_id)
            if blob is None or blob.workspace_id != workspace_id:
                return ""
            return blob.content.decode("utf-8", errors="replace")

    return Container(
        settings=settings,
        engine=engine,
        session_factory=session_factory,
        authz=authz,
        model_config=model_config,
        run=run_port,
        audit=audit,
        identity=identity,
        registration=RegistrationService(
            session_factory,
            identity,
            rate_limiter=LoginRateLimiter(
                max_failures=settings.register_rate_limit_max,
                window_seconds=settings.register_rate_limit_window_seconds,
                cooldown_seconds=settings.register_rate_limit_cooldown_seconds,
            ),
        ),
        tenancy=TenancyService(session_factory, audit=audit),
        model_config_service=ModelConfigService(
            session_factory,
            master_key,
            settings.master_key_version,
            audit=audit,
            runtime_lookup=model_config.get_runtime,
        ),
        runtime_control=RuntimeControlService(session_factory),
        knowledge=KnowledgeService(session_factory, authz, audit=audit, maintenance=cleanup),
        documents=DocumentService(session_factory, authz, maintenance=cleanup),
        content_reader=ContentReaderAdapter(
            session_factory,
            read_version_text=_read_version_text,
            read_chunk=chunk_store.read_chunk_text,
        ),
        version_judge=KnowledgeVersionJudge(),
        publisher=KnowledgePublisher(),
        embedding_provider=ingestion._embedding_provider(),
        chat_provider=chat_provider,
        rerank_provider=RerankProvider(model_config.get_runtime),
        ingestion=ingestion,
        ingestion_queue=ingestion_queue,
        version_status=version_status,
        job_maintenance=JobMaintenance(session_factory, version_status),
        kb_scope=kb_scope,
        embedding_migration=embedding_migration,
        index_rebuild=index_rebuild,
        retrieval_settings=RetrievalSettingsService(
            session_factory,
            defaults=RetrievalQuerySettings(
                top_k=settings.retrieval_top_k,
                candidate_pool=settings.retrieval_candidate_pool,
                rrf_k=settings.retrieval_rrf_k,
                min_score=settings.retrieval_min_score,
                rrf_min_score=settings.retrieval_rrf_min_score,
                rerank_top_n=settings.retrieval_rerank_top_n,
                rerank_relative_floor=settings.retrieval_rerank_relative_floor,
            ),
            audit=audit,
        ),
    )
