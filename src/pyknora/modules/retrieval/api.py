"""授权检索与引用二次鉴权 HTTP 路由（FR-S1-05）。

由 ``app/routers.py`` 自动发现并挂载在 ``/api/v1`` 下。
严格遵循「可信身份 → 获授权知识库与生效版本集合 → 限定范围检索 → 二次鉴权返回证据」。
"""

from __future__ import annotations

import uuid
from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from pyknora.contracts.enums import GrantLevel
from pyknora.contracts.identity import AuthContext, AuthzPort
from pyknora.contracts.knowledge import SourceExcerpt, SourceRef
from pyknora.contracts.retrieval import Evidence
from pyknora.modules.retrieval.models import IndexGeneration
from pyknora.shared.web.dependencies import current_context, get_authz, require_admin, require_csrf

router = APIRouter(prefix="/workspaces/{workspace_id}/retrieval", tags=["retrieval"])


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=2000)
    kb_ids: list[uuid.UUID] = Field(min_length=1)
    top_k: int | None = Field(default=None, ge=1, le=50)


class RetrievalTraceView(BaseModel):
    """本次检索走了哪条路径、有没有降级，供前端与评测观察。"""

    model_config = ConfigDict(extra="forbid")

    mode: str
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
    default_top_k, min_score = container.get_retrieval_settings(ctx.workspace_id)
    outcome = await container.authorized_search_with_trace(
        ctx,
        body.kb_ids,
        body.query,
        top_k=body.top_k or default_top_k,
        min_score=min_score,
    )
    return SearchResponse(
        query=body.query,
        total=len(outcome.evidence),
        items=outcome.evidence,
        retrieval=RetrievalTraceView(**asdict(outcome.trace)),
    )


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
