"""授权检索与引用二次鉴权 HTTP 路由（FR-S1-05）。

由 ``app/routers.py`` 自动发现并挂载在 ``/api/v1`` 下。
严格遵循「可信身份 → 获授权知识库与生效版本集合 → 限定范围检索 → 二次鉴权返回证据」。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Uuid, column, select, table

from pyknora.contracts.enums import GrantLevel
from pyknora.contracts.identity import AuthContext, AuthzPort
from pyknora.contracts.knowledge import SourceExcerpt, SourceLocator, SourceRef
from pyknora.contracts.retrieval import Evidence
from pyknora.contracts.runtime import ExecutionBudget
from pyknora.modules.retrieval.adapters.retrieval import PostgresRecall
from pyknora.modules.retrieval.fusion import SourceKey
from pyknora.modules.retrieval.models import IndexGeneration
from pyknora.modules.retrieval.service import Excerpt, RetrievalService
from pyknora.shared.web.dependencies import current_context, get_authz, require_admin, require_csrf

router = APIRouter(prefix="/workspaces/{workspace_id}/retrieval", tags=["retrieval"])


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=2000)
    kb_ids: list[uuid.UUID] = Field(min_length=1)
    top_k: int = Field(default=10, ge=1, le=50)


class SearchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str
    total: int
    items: list[Evidence]


@router.post("/search", response_model=SearchResponse)
async def authorized_search(
    body: SearchRequest,
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
) -> SearchResponse:
    """权限前置过滤的授权混合检索（FR-S1-05）。"""
    scope = await authz.require_kbs(ctx, body.kb_ids, GrantLevel.READ)
    container = request.app.state.container
    active_scope = await container.content_reader.active_scope(scope, tx=None)
    if not active_scope.active_version_ids:
        return SearchResponse(query=body.query, total=0, items=[])

    async def embed_query(active, query: str, budget: ExecutionBudget):
        del budget
        return await container.embedding_provider.embed_texts(active.scope.context, [query])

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
            ex = await container.content_reader.get_excerpt(active.scope.context, ref)
        except Exception:
            return None
        return Excerpt(
            source=source,
            text=ex.text,
            title=ex.title,
            locator=ex.locator or SourceLocator(kind="SECTION", section_path=[ex.title]),
        )

    async with container.session_factory() as db:
        conn = await db.connection()
        recall = PostgresRecall(conn, active_versions_for, candidate_limit=max(body.top_k * 2, 20))
        service = RetrievalService(embed_query, recall, read_excerpt, limit=body.top_k)
        budget = ExecutionBudget(
            deadline_at=datetime.now(UTC) + timedelta(seconds=30),
            remaining_steps=10,
            remaining_tokens=4000,
            remaining_calls=10,
        )
        items = await service.hybrid_search(active_scope, body.query, budget)

    return SearchResponse(query=body.query, total=len(items), items=items)


@router.post("/excerpts", response_model=SourceExcerpt)
async def get_authorized_excerpt(
    source_ref: SourceRef,
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
) -> SourceExcerpt:
    """引用原文实时二次鉴权读取（撤权/删除/旧版立即拒绝）。"""
    await authz.require_kbs(ctx, [source_ref.kb_id], GrantLevel.READ)
    container = request.app.state.container
    return await container.content_reader.get_excerpt(ctx, source_ref)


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


class RetrievalSettingsView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    top_k: int = Field(ge=1, le=50)
    min_score: float = Field(ge=0.0, le=1.0)


@router.get("/settings", response_model=RetrievalSettingsView)
async def get_retrieval_settings(
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
) -> RetrievalSettingsView:
    """获取当前工作区检索参数（top_k 与召回分数阈值 min_score）。"""
    top_k, min_score = request.app.state.container.get_retrieval_settings(ctx.workspace_id)
    return RetrievalSettingsView(top_k=top_k, min_score=min_score)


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
    """管理员配置当前工作区的检索 top_k 与召回阈值 min_score。"""
    request.app.state.container.set_retrieval_settings(
        ctx.workspace_id, top_k=body.top_k, min_score=body.min_score
    )
    return body
