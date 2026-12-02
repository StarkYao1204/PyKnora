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
from sqlalchemy import column, select, values

from pyknora.contracts.enums import GrantLevel
from pyknora.contracts.identity import AuthContext, AuthzPort
from pyknora.contracts.knowledge import SourceExcerpt, SourceLocator, SourceRef
from pyknora.contracts.retrieval import Evidence
from pyknora.contracts.runtime import ExecutionBudget
from pyknora.modules.retrieval.adapters.retrieval import PostgresRecall
from pyknora.modules.retrieval.fusion import SourceKey
from pyknora.modules.retrieval.service import Excerpt, RetrievalService
from pyknora.shared.web.dependencies import current_context, get_authz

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
        return await container.embedding_provider.embed_texts(
            active.scope.context, [query]
        )

    async def active_versions_for(active):
        v = values(column("version_id"), name="active_versions").data(
            [(vid,) for vid in active.active_version_ids]
        )
        return select(v.c.version_id)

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
