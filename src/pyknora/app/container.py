"""端口实现注入（真实/Fake）。

阶段 1 只装配基础设施；业务端口由后续任务注入。开发模式可装 Fake，生产模式
启动时核验真实配置，缺配置直接拒绝启动。
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import Uuid, column, insert, select, table
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.app.ingest_runtime import IngestionRuntime
from pyknora.contracts.enums import GenerationStatus, GrantLevel, ModelType, SourceType
from pyknora.contracts.identity import AuthContext, AuthzPort
from pyknora.contracts.knowledge import SourceLocator, SourceRef
from pyknora.contracts.models import ModelConfigPort
from pyknora.contracts.retrieval import ConfigFingerprint, Evidence
from pyknora.contracts.runtime import ExecutionBudget, RunPort
from pyknora.modules.identity.accounts.service import IdentityService
from pyknora.modules.identity.adapters.authz import AuthzAdapter
from pyknora.modules.identity.tenancy.service import TenancyService
from pyknora.modules.ingestion.models import SourceBlob
from pyknora.modules.ingestion.parsing import FileParser
from pyknora.modules.knowledge.content_reader import ContentReaderAdapter
from pyknora.modules.knowledge.service import DocumentService, KnowledgeService
from pyknora.modules.knowledge.versioning import KnowledgePublisher, KnowledgeVersionJudge
from pyknora.modules.models.adapters.model_config import ModelConfigAdapter
from pyknora.modules.models.config.service import ModelConfigService
from pyknora.modules.models.providers.chat import ChatProvider
from pyknora.modules.models.providers.embeddings import EmbeddingProvider
from pyknora.modules.models.providers.rerank import RerankProvider
from pyknora.modules.retrieval.adapters.retrieval import PostgresRecall
from pyknora.modules.retrieval.fusion import SourceKey
from pyknora.modules.retrieval.models import IndexGeneration
from pyknora.modules.retrieval.service import (
    Excerpt,
    RetrievalOutcome,
    RetrievalService,
    RetrievalTrace,
)
from pyknora.modules.runtime.adapters.run import RunAdapter
from pyknora.modules.runtime.service import RuntimeControlService
from pyknora.settings import Settings
from pyknora.shared.db.engine import make_engine, make_session_factory
from pyknora.shared.security.envelope import derive_master_key

# 开发环境主密钥缺失时的固定兜底，仅用于本地启动；生产由 _verify 强制非空。
_DEV_MASTER_KEY = "dev-insecure-master-key-not-for-production"


@dataclass
class Container:
    settings: Settings
    engine: AsyncEngine
    session_factory: sessionmaker[AsyncSession]
    authz: AuthzPort
    model_config: ModelConfigPort
    run: RunPort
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
    _retrieval_settings: dict[uuid.UUID, tuple[int, float]] = field(default_factory=dict)

    def get_retrieval_settings(self, workspace_id: uuid.UUID) -> tuple[int, float]:
        return self._retrieval_settings.get(
            workspace_id, (self.settings.retrieval_top_k, self.settings.retrieval_min_score)
        )

    def set_retrieval_settings(
        self, workspace_id: uuid.UUID, *, top_k: int, min_score: float
    ) -> None:
        self._retrieval_settings[workspace_id] = (top_k, min_score)

    async def authorized_search(
        self,
        ctx: AuthContext,
        kb_ids: list[uuid.UUID],
        query: str,
        *,
        top_k: int = 10,
        min_score: float | None = None,
    ) -> list[Evidence]:
        """跨模块复用的授权混合检索（供 qa/api 使用），只返回证据。"""
        outcome = await self.authorized_search_with_trace(
            ctx, kb_ids, query, top_k=top_k, min_score=min_score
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
    ) -> RetrievalOutcome:
        """授权混合检索的完整结果，附带融合与精排的诊断信息。"""
        scope = await self.authz.require_kbs(ctx, kb_ids, GrantLevel.READ)
        active_scope = await self.content_reader.active_scope(scope, tx=None)
        settings = self.settings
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
                column("deleted_at"),
            )
            return select(
                docs.c.workspace_id,
                docs.c.kb_id,
                docs.c.document_id,
                docs.c.active_version_id.label("version_id"),
            ).where(
                docs.c.workspace_id == active.scope.context.workspace_id,
                docs.c.kb_id.in_(active.scope.kb_ids),
                docs.c.deleted_at.is_(None),
                docs.c.active_version_id.is_not(None),
            )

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
                candidate_limit=max(top_k * 2, settings.retrieval_candidate_pool),
            )
            service = RetrievalService(
                embed_query,
                recall,
                read_excerpt,
                limit=top_k,
                rerank=self.rerank_provider,
                rrf_k=settings.retrieval_rrf_k,
                candidate_pool=settings.retrieval_candidate_pool,
                rerank_top_n=settings.retrieval_rerank_top_n,
                # 检索预算与 HTTP 客户端超时取小者，避免「配了 30 秒实际只有 3 秒」的错觉
                rerank_timeout_s=min(
                    settings.retrieval_rerank_timeout_ms, settings.rerank_timeout_ms
                )
                / 1000.0,
                min_score=settings.retrieval_min_score if min_score is None else min_score,
                rrf_min_score=settings.retrieval_rrf_min_score,
                rerank_relative_floor=settings.retrieval_rerank_relative_floor,
            )
            budget = ExecutionBudget(
                deadline_at=datetime.now(UTC) + timedelta(seconds=30),
                remaining_steps=10,
                remaining_tokens=4000,
                remaining_calls=10,
            )
            return await service.search(active_scope, query, budget)

    async def ensure_default_generation(self, ctx: AuthContext, kb_id: uuid.UUID) -> uuid.UUID:
        """若知识库尚无 ACTIVE 索引代次，自动初始化默认 G1 并返回其 ID。"""
        async with self.session_factory() as db:
            existing = (
                await db.execute(
                    select(IndexGeneration.id).where(
                        IndexGeneration.workspace_id == ctx.workspace_id,
                        IndexGeneration.kb_id == kb_id,
                        IndexGeneration.status == GenerationStatus.ACTIVE,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                return existing

            embedding_config_id = uuid.uuid5(uuid.NAMESPACE_URL, f"pyknora/default-emb/{kb_id}")
            try:
                runtime = await self.model_config.get_runtime(
                    ctx.workspace_id, ModelType.EMBEDDING, None
                )
                embedding_config_id = runtime.model_config_id
            except Exception:
                pass

            raw_fp = f"g1:{ctx.workspace_id}:{kb_id}:{embedding_config_id}:800:100:v1"
            fp = ConfigFingerprint(
                chunk_size=800,
                chunk_overlap=100,
                embedding_config_id=embedding_config_id,
                preprocessing_version="v1",
                fingerprint_sha256=hashlib.sha256(raw_fp.encode()).hexdigest(),
            )
            gen_id = uuid.uuid4()
            await db.execute(
                insert(IndexGeneration).values(
                    id=gen_id,
                    workspace_id=ctx.workspace_id,
                    kb_id=kb_id,
                    status=GenerationStatus.ACTIVE,
                    config_fingerprint=fp.model_dump(mode="json"),
                    fingerprint_sha256=fp.fingerprint_sha256,
                )
            )
            await db.commit()
            return gen_id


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


def build_container(settings: Settings) -> Container:
    if settings.app_env == "production":
        _verify_production_settings(settings)
    engine = make_engine(settings)
    session_factory = make_session_factory(engine)
    master_key_raw = settings.master_key or (
        _DEV_MASTER_KEY if settings.app_env != "production" else ""
    )
    master_key = derive_master_key(master_key_raw)
    authz = AuthzAdapter(session_factory)
    model_config = ModelConfigAdapter(session_factory, master_key, settings=settings)
    ingestion = IngestionRuntime(session_factory, master_key, settings=settings)
    chat_provider = ChatProvider(
        model_config.get_runtime, default_temperature=settings.chat_temperature
    )

    async def _read_version_text(workspace_id: uuid.UUID, version_id: uuid.UUID) -> str:
        async with session_factory() as db:
            blob = await db.get(SourceBlob, version_id)
            if blob is None or blob.workspace_id != workspace_id:
                return ""
            # 不能直接 .decode("utf-8") —— DOCX/PDF 是二进制，硬解会出乱码。
            # 必须走完整的格式嗅探 + 解析链路。
            try:
                parser = FileParser()
                parsed = await parser.parse(
                    AuthContext(
                        request_id="", actor_type="", actor_id="", workspace_id=workspace_id
                    ),
                    blob.content,
                    SourceType.FILE,
                )
                return parsed.text
            except Exception:
                # 解析失败兜底：退回 replace 解码保证不 500（虽然可能还是乱码）。
                return blob.content.decode("utf-8", errors="replace")

    return Container(
        settings=settings,
        engine=engine,
        session_factory=session_factory,
        authz=authz,
        model_config=model_config,
        run=RunAdapter(session_factory),
        identity=IdentityService(session_factory, settings.session_ttl_seconds),
        tenancy=TenancyService(session_factory, authz),
        model_config_service=ModelConfigService(
            session_factory, master_key, settings.master_key_version
        ),
        runtime_control=RuntimeControlService(session_factory),
        knowledge=KnowledgeService(session_factory, authz),
        documents=DocumentService(session_factory, authz),
        content_reader=ContentReaderAdapter(session_factory, read_version_text=_read_version_text),
        version_judge=KnowledgeVersionJudge(),
        publisher=KnowledgePublisher(),
        embedding_provider=ingestion._embedding_provider(),
        chat_provider=chat_provider,
        rerank_provider=RerankProvider(model_config.get_runtime),
        ingestion=ingestion,
    )
