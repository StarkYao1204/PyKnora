"""授权检索与引用二次鉴权 HTTP 路由（FR-S1-05）。

由 ``app/routers.py`` 自动发现并挂载在 ``/api/v1`` 下。
严格遵循「可信身份 → 获授权知识库与生效版本集合 → 限定范围检索 → 二次鉴权返回证据」。
"""

from __future__ import annotations

import uuid
from dataclasses import asdict
from datetime import UTC, datetime
from functools import partial
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from pyknora.contracts.enums import AuditOutcome, GenerationStatus, GrantLevel, ModelType
from pyknora.contracts.identity import AuthContext, AuthzPort
from pyknora.contracts.knowledge import SourceExcerpt, SourceRef
from pyknora.contracts.models import EmbeddingMigrationPlan
from pyknora.contracts.retrieval import (
    ConfigFingerprint,
    EmbeddingMigrationView,
    Evidence,
    GenerationView,
    IndexBuildSettings,
    IndexRebuildPlan,
    RetrievalQuerySettings,
    RetrievalSettingsView,
    ValidationReport,
)
from pyknora.modules.retrieval.generation_activation import GenerationActivationService
from pyknora.modules.retrieval.generation_build import GenerationBuildService
from pyknora.modules.retrieval.generation_snapshot import snapshot_from_active
from pyknora.modules.retrieval.generation_validation import GenerationValidationService
from pyknora.modules.retrieval.keyword import tokenize_keywords
from pyknora.modules.retrieval.models import IndexGeneration
from pyknora.modules.retrieval.settings_service import RetrievalSettingsService
from pyknora.shared.web.dependencies import current_context, get_authz, require_admin, require_csrf
from pyknora.shared.web.errors import invalid_state, not_found

router = APIRouter(prefix="/workspaces/{workspace_id}/retrieval", tags=["retrieval"])


def _settings_service(request: Request) -> RetrievalSettingsService:
    settings = request.app.state.settings
    container = request.app.state.container
    return RetrievalSettingsService(
        container.session_factory,
        defaults=RetrievalQuerySettings(
            top_k=settings.retrieval_top_k,
            candidate_pool=settings.retrieval_candidate_pool,
            rrf_k=settings.retrieval_rrf_k,
            min_score=settings.retrieval_min_score,
            rrf_min_score=settings.retrieval_rrf_min_score,
            rerank_top_n=settings.retrieval_rerank_top_n,
            rerank_relative_floor=settings.retrieval_rerank_relative_floor,
        ),
        audit=getattr(container, "audit", None),
    )


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=2000)
    kb_ids: list[uuid.UUID] = Field(min_length=1)
    top_k: int | None = Field(default=None, ge=1, le=50)
    # hybrid（默认）：向量 ∪ 关键词融合；vector：仅向量一路，便于对照与回滚。
    mode: Literal["hybrid", "vector"] = "hybrid"
    # 单次检索的阈值覆盖（调试 / 评测用）：不传就用工作区保存的值。
    min_score: float | None = Field(default=None, ge=0, le=1)
    rrf_min_score: float | None = Field(default=None, ge=0, le=1)


class RetrievalTraceView(BaseModel):
    """本次检索走了哪条路径、有没有降级，供前端与评测观察。"""

    model_config = ConfigDict(extra="forbid")

    mode: str
    recall: str = "hybrid"
    degraded_reason: str | None = None
    rrf_candidates: int = Field(ge=0)
    rerank_candidates: int = Field(ge=0)
    evidence_count: int = Field(ge=0)
    elapsed_ms: float = Field(ge=0)


class SearchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str
    total: int
    items: list[Evidence]
    retrieval: RetrievalTraceView


@router.post("/search", response_model=SearchResponse)
async def authorized_search(
    body: SearchRequest,
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
) -> SearchResponse:
    """权限前置过滤的授权混合检索（FR-S1-05）。"""
    await authz.require_kbs(ctx, body.kb_ids, GrantLevel.READ)
    container = request.app.state.container
    view = await _settings_service(request).get(ctx.workspace_id)
    query = view.query
    overrides = {
        field: value
        for field, value in (
            ("min_score", body.min_score),
            ("rrf_min_score", body.rrf_min_score),
        )
        if value is not None
    }
    if overrides:
        query = query.model_copy(update=overrides)

    async def rewrite(text: str) -> str:
        return await container.rewrite_query(ctx, text, [])

    # 整份工作区检索参数交给容器：候选池、RRF k、两路权重、精排开关与预算都要生效，
    # 与问答路径保持同一口径；只传 top_k 与两个阈值会让这些参数「保存了但不生效」。
    outcome = await container.authorized_search_with_trace(
        ctx,
        body.kb_ids,
        body.query,
        top_k=body.top_k or query.top_k,
        settings=query,
        mode=body.mode or query.default_mode,
        rewrite=rewrite if query.query_rewrite_enabled else None,
    )
    return SearchResponse(
        query=body.query,
        total=len(outcome.evidence),
        items=outcome.evidence,
        retrieval=RetrievalTraceView(recall=body.mode, **asdict(outcome.trace)),
    )


@router.post("/excerpts", response_model=SourceExcerpt)
async def get_authorized_excerpt(
    source_ref: SourceRef,
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
    quote_hash: Annotated[str | None, Query(pattern=r"^[0-9a-f]{64}$")] = None,
) -> SourceExcerpt:
    """引用原文实时二次鉴权读取（撤权/删除/旧版立即拒绝）。

    传入 ``quote_hash`` 时复核正文未变（历史引用用它确认没有被替换）。
    """
    await authz.require_kbs(ctx, [source_ref.kb_id], GrantLevel.READ)
    container = request.app.state.container
    return await container.content_reader.get_excerpt(ctx, source_ref, quote_hash=quote_hash)


class GenerationSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    generation_id: uuid.UUID
    kb_id: uuid.UUID
    status: str


@router.post(
    "/knowledge-bases/{kb_id}/generations/init-g1",
    response_model=GenerationSummary,
    dependencies=[Depends(require_csrf)],
)
async def init_default_generation(
    kb_id: uuid.UUID,
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
) -> GenerationSummary:
    """初始化（或返回已有）知识库的默认生效索引代次 G1。"""
    await authz.require_kbs(ctx, [kb_id], GrantLevel.MANAGE)
    container = request.app.state.container
    gen_id = await container.ensure_default_generation(ctx, kb_id)
    async with container.session_factory() as db:
        row = (
            await db.execute(select(IndexGeneration).where(IndexGeneration.id == gen_id))
        ).scalar_one()
    return GenerationSummary(
        generation_id=row.id,
        kb_id=row.kb_id,
        status=row.status.value if hasattr(row.status, "value") else str(row.status),
    )


@router.get(
    "/knowledge-bases/{kb_id}/generations",
    response_model=list[GenerationSummary],
)
async def list_generations(
    kb_id: uuid.UUID,
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
) -> list[GenerationSummary]:
    """列出知识库的所有索引代次（G1/G2）。"""
    await authz.require_kbs(ctx, [kb_id], GrantLevel.READ)
    container = request.app.state.container
    async with container.session_factory() as db:
        rows = (
            (
                await db.execute(
                    select(IndexGeneration)
                    .where(
                        IndexGeneration.workspace_id == ctx.workspace_id,
                        IndexGeneration.kb_id == kb_id,
                    )
                    .order_by(IndexGeneration.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
    return [
        GenerationSummary(
            generation_id=r.id,
            kb_id=r.kb_id,
            status=r.status.value if hasattr(r.status, "value") else str(r.status),
        )
        for r in rows
    ]


@router.get("/settings", response_model=RetrievalSettingsView)
async def get_retrieval_settings(
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
) -> RetrievalSettingsView:
    """获取当前工作区检索参数（查询期 + 索引期 + 是否需要重建）。"""
    return await _settings_service(request).get(ctx.workspace_id)


@router.put(
    "/settings",
    response_model=RetrievalSettingsView,
    dependencies=[Depends(require_csrf)],
)
async def update_retrieval_settings(
    body: RetrievalSettingsView,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_admin)],
) -> RetrievalSettingsView:
    """管理员配置当前工作区的检索参数；查询期立即生效，索引期需重建。"""
    return await _settings_service(request).set(ctx, body)


class StartRebuildRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kb_id: uuid.UUID
    # 不传时使用当前工作区已保存的索引期参数。
    settings: IndexBuildSettings | None = None


@router.post(
    "/index-rebuilds",
    response_model=IndexRebuildPlan,
    dependencies=[Depends(require_csrf)],
)
async def start_index_rebuild(
    body: StartRebuildRequest,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
) -> IndexRebuildPlan:
    """按索引期参数发起全量重建；完成后自动激活候选代次。"""
    await authz.require_kbs(ctx, [body.kb_id], GrantLevel.MANAGE)
    settings = body.settings or (await _settings_service(request).get(ctx.workspace_id)).index
    return await request.app.state.container.index_rebuild.start(ctx, body.kb_id, settings)


@router.get("/index-rebuilds/{plan_id}", response_model=IndexRebuildPlan)
async def get_index_rebuild(
    plan_id: uuid.UUID,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_admin)],
) -> IndexRebuildPlan:
    """查询索引重建进度与失败原因。"""
    return await request.app.state.container.index_rebuild.get(ctx, plan_id)


class _BuildOnlyWriter:
    """build 路由只创建候选代次；批量向量写入仍由入库流水线负责。"""

    async def upsert_pending(self, *args, **kwargs) -> int:
        raise invalid_state("索引批次写入请走入库流水线，运维 build 路由只触发代次构建。")

    async def delete_version(self, *args, **kwargs) -> int:
        raise invalid_state("索引清理请走入库流水线。")


async def _generation_kb(
    container: object, workspace_id: uuid.UUID, generation_id: uuid.UUID
) -> uuid.UUID:
    async with container.session_factory() as db:
        kb_id = (
            await db.execute(
                select(IndexGeneration.kb_id).where(
                    IndexGeneration.workspace_id == workspace_id,
                    IndexGeneration.id == generation_id,
                )
            )
        ).scalar_one_or_none()
    if kb_id is None:
        raise not_found("索引代次不存在。")
    return kb_id


def _snapshot_with_target(container: object, ctx: AuthContext, kb_id: uuid.UUID, connection):
    """校验快照钩子：换配置时用目标配置重新嵌入样本（最多 3 条）。"""

    async def read_text(source: SourceRef) -> str:
        excerpt = await container.content_reader.get_excerpt(ctx, source)
        return excerpt.text

    async def embed_for_config(config_id: uuid.UUID, texts):
        async with container.session_factory() as db:
            active = (
                await db.execute(
                    select(IndexGeneration.config_fingerprint).where(
                        IndexGeneration.workspace_id == ctx.workspace_id,
                        IndexGeneration.kb_id == kb_id,
                        IndexGeneration.status == GenerationStatus.ACTIVE,
                    )
                )
            ).scalar_one_or_none()
        from_config = config_id
        if isinstance(active, dict) and active.get("embedding_config_id"):
            from_config = uuid.UUID(str(active["embedding_config_id"]))
        plan = EmbeddingMigrationPlan(
            plan_id=uuid.uuid4(),
            workspace_id=ctx.workspace_id,
            from_config_id=from_config,
            to_config_id=config_id,
            active_version_snapshot_sha256="0" * 64,
            created_at=datetime.now(UTC),
        )
        return await container.embedding_provider.embed_texts(ctx, texts, plan)

    return partial(
        snapshot_from_active,
        connection,
        read_text=read_text,
        embed_for_config=embed_for_config,
        tokenize=tokenize_keywords,
    )


@router.post(
    "/knowledge-bases/{kb_id}/generations/build",
    response_model=GenerationView,
    dependencies=[Depends(require_csrf)],
)
async def build_generation(
    kb_id: uuid.UUID,
    fingerprint: ConfigFingerprint,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
) -> GenerationView:
    """触发 G2 离线构建：创建 BUILDING 候选代次，当前 ACTIVE 代次继续对外服务。"""
    container = request.app.state.container
    async with container.session_factory() as db:
        connection = await db.connection()
        service = GenerationBuildService(lambda _: connection, authz, _BuildOnlyWriter())
        view = await service.start_build(ctx, kb_id, fingerprint, connection)
        await db.commit()
    return view


@router.post(
    "/generations/{generation_id}/validate",
    response_model=ValidationReport,
    dependencies=[Depends(require_csrf)],
)
async def validate_generation(
    generation_id: uuid.UUID,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
) -> ValidationReport:
    """四维校验候选代次：数量、隔离、引用完整性与双路样本检索。"""
    container = request.app.state.container
    kb_id = await _generation_kb(container, ctx.workspace_id, generation_id)
    async with container.session_factory() as db:
        connection = await db.connection()
        service = GenerationValidationService(
            lambda _: connection,
            authz,
            container.content_reader,
            _snapshot_with_target(container, ctx, kb_id, connection),
        )
        report = await service.validate(ctx, generation_id, connection)
        await db.commit()
    return report


@router.post(
    "/generations/{generation_id}/activate",
    response_model=GenerationView,
    dependencies=[Depends(require_csrf)],
)
async def activate_generation(
    generation_id: uuid.UUID,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
) -> GenerationView:
    """校验通过后原子切换 ACTIVE 代次，并写入迁移审计记录。"""
    container = request.app.state.container
    kb_id = await _generation_kb(container, ctx.workspace_id, generation_id)
    async with container.session_factory() as db:
        connection = await db.connection()
        validation = GenerationValidationService(
            lambda _: connection,
            authz,
            container.content_reader,
            _snapshot_with_target(container, ctx, kb_id, connection),
        )
        service = GenerationActivationService(
            lambda _: connection,
            authz,
            validation,
            container.content_reader.active_scope,
            switch_embedding=lambda workspace_id, config_id, tx: (
                container.model_config.switch_active(
                    workspace_id, ModelType.EMBEDDING, config_id, tx
                )
            ),
        )
        view = await service.activate(ctx, kb_id, generation_id, connection)
        await db.commit()
    await container.audit.record(
        ctx,
        "GENERATION_ACTIVATED",
        AuditOutcome.SUCCESS,
        target_type="GENERATION",
        target_id=generation_id,
    )
    return view


class RollbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=500)


@router.post(
    "/generations/{generation_id}/rollback",
    response_model=GenerationView,
    dependencies=[Depends(require_csrf)],
)
async def rollback_generation(
    generation_id: uuid.UUID,
    body: RollbackRequest,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
) -> GenerationView:
    """回滚到已退役代次，原因写入迁移审计记录。"""
    container = request.app.state.container
    kb_id = await _generation_kb(container, ctx.workspace_id, generation_id)
    async with container.session_factory() as db:
        connection = await db.connection()
        validation = GenerationValidationService(
            lambda _: connection,
            authz,
            container.content_reader,
            _snapshot_with_target(container, ctx, kb_id, connection),
        )
        service = GenerationActivationService(
            lambda _: connection,
            authz,
            validation,
            container.content_reader.active_scope,
            switch_embedding=lambda workspace_id, config_id, tx: (
                container.model_config.switch_active(
                    workspace_id, ModelType.EMBEDDING, config_id, tx
                )
            ),
        )
        view = await service.rollback(ctx, kb_id, generation_id, body.reason, connection)
        await db.commit()
    await container.audit.record(
        ctx,
        "GENERATION_ROLLED_BACK",
        AuditOutcome.SUCCESS,
        target_type="GENERATION",
        target_id=generation_id,
        reason_code=None,
    )
    return view


class StartEmbeddingMigrationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to_config_id: uuid.UUID


@router.post(
    "/knowledge-bases/{kb_id}/embedding-migrations",
    response_model=EmbeddingMigrationView,
    dependencies=[Depends(require_csrf)],
)
async def start_embedding_migration(
    kb_id: uuid.UUID,
    body: StartEmbeddingMigrationRequest,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_admin)],
) -> EmbeddingMigrationView:
    """发起换 Embedding 配置的索引迁移（D8）。

    同一目标配置重复发起：RUNNING 幂等返回原计划；READY 复用候选代次补跑
    （迁移期间新上传的文档据此补齐）；FAILED 新建候选代次与计划。
    """
    container = request.app.state.container
    view = await container.embedding_migration.start(ctx, kb_id, body.to_config_id)
    await container.audit.record(
        ctx,
        "EMBEDDING_MIGRATION_STARTED",
        AuditOutcome.SUCCESS,
        target_type="KNOWLEDGE_BASE",
        target_id=kb_id,
    )
    return view


@router.get(
    "/embedding-migrations/{plan_id}",
    response_model=EmbeddingMigrationView,
)
async def get_embedding_migration(
    plan_id: uuid.UUID,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_admin)],
) -> EmbeddingMigrationView:
    """查看迁移计划与进度（已处理 / 总文档数、失败原因）。"""
    container = request.app.state.container
    return await container.embedding_migration.get(ctx, plan_id)
