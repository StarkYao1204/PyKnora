"""知识库与文档 HTTP 路由（FR-S1-01 / FR-S1-02）。

由 ``app/routers.py`` 自动发现并挂载在 ``/api/v1`` 下。
所有接口均通过 ``current_context`` 从服务端会话派生可信 ``AuthContext``，
变更接口强制校验 CSRF。
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from pyknora.contracts.common import Ack
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.knowledge import (
    DocumentView,
    EnsurePersonalKbResult,
    KbView,
    VersionView,
)
from pyknora.modules.knowledge.service import DocumentService, KnowledgeService
from pyknora.shared.web.dependencies import current_context, require_csrf
from pyknora.shared.web.errors import not_found

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["knowledge"])


def _get_knowledge(request: Request) -> KnowledgeService:
    return request.app.state.container.knowledge


def _get_documents(request: Request) -> DocumentService:
    return request.app.state.container.documents


class CreateKbBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    # 管理员可为指定成员建个人知识库；普通用户不能调用建库接口。
    owner_user_id: uuid.UUID | None = None


class UpdateKbBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)


class CreateDocumentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 与 documents.title 的列宽一致（255）；超出会在落库时才报错，不如入口直接拒绝。
    title: str = Field(min_length=1, max_length=255)
    source_type: str = Field(default="upload", min_length=1, max_length=32)


@router.post(
    "/knowledge-bases",
    response_model=KbView,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_csrf)],
)
async def create_knowledge_base(
    body: CreateKbBody,
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
    svc: Annotated[KnowledgeService, Depends(_get_knowledge)],
) -> KbView:
    if body.owner_user_id is not None and body.owner_user_id != ctx.actor_id:
        # 管理员替别的成员建个人库：归属人必须是本工作区里启用的成员。
        # 不校验的话会建出一个挂在不存在的账号上、谁也用不了的库。
        tenancy = request.app.state.container.tenancy
        if not await tenancy.is_enabled_member(ctx.workspace_id, body.owner_user_id):
            raise not_found("归属成员不存在或已停用。")
    return await svc.create_knowledge_base(
        ctx,
        name=body.name,
        description=body.description,
        owner_user_id=body.owner_user_id,
    )


@router.post(
    "/knowledge-bases/personal",
    response_model=EnsurePersonalKbResult,
    dependencies=[Depends(require_csrf)],
)
async def ensure_personal_knowledge_base(
    ctx: Annotated[AuthContext, Depends(current_context)],
    svc: Annotated[KnowledgeService, Depends(_get_knowledge)],
) -> EnsurePersonalKbResult:
    """确保当前用户有个人知识库（首次调用自动创建）。"""
    return await svc.ensure_personal_kb(ctx)


@router.get("/knowledge-bases", response_model=list[KbView])
async def list_knowledge_bases(
    ctx: Annotated[AuthContext, Depends(current_context)],
    svc: Annotated[KnowledgeService, Depends(_get_knowledge)],
) -> list[KbView]:
    return await svc.list_knowledge_bases(ctx)


@router.get("/knowledge-bases/{kb_id}", response_model=KbView)
async def get_knowledge_base(
    kb_id: uuid.UUID,
    ctx: Annotated[AuthContext, Depends(current_context)],
    svc: Annotated[KnowledgeService, Depends(_get_knowledge)],
) -> KbView:
    return await svc.get_knowledge_base(ctx, kb_id)


@router.patch(
    "/knowledge-bases/{kb_id}",
    response_model=KbView,
    dependencies=[Depends(require_csrf)],
)
async def update_knowledge_base(
    kb_id: uuid.UUID,
    body: UpdateKbBody,
    ctx: Annotated[AuthContext, Depends(current_context)],
    svc: Annotated[KnowledgeService, Depends(_get_knowledge)],
) -> KbView:
    return await svc.update_knowledge_base(ctx, kb_id, name=body.name, description=body.description)


@router.delete(
    "/knowledge-bases/{kb_id}",
    response_model=Ack,
    dependencies=[Depends(require_csrf)],
)
async def delete_knowledge_base(
    kb_id: uuid.UUID,
    ctx: Annotated[AuthContext, Depends(current_context)],
    svc: Annotated[KnowledgeService, Depends(_get_knowledge)],
    confirm: bool = Query(default=False),
) -> Ack:
    return await svc.delete_knowledge_base(ctx, kb_id, confirm=confirm)


@router.post(
    "/knowledge-bases/{kb_id}/documents",
    response_model=DocumentView,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_csrf)],
)
async def create_document(
    kb_id: uuid.UUID,
    body: CreateDocumentBody,
    ctx: Annotated[AuthContext, Depends(current_context)],
    svc: Annotated[DocumentService, Depends(_get_documents)],
) -> DocumentView:
    return await svc.create_document(
        ctx, kb_id=kb_id, title=body.title, source_type=body.source_type
    )


@router.get("/knowledge-bases/{kb_id}/documents", response_model=list[DocumentView])
async def list_documents(
    kb_id: uuid.UUID,
    ctx: Annotated[AuthContext, Depends(current_context)],
    svc: Annotated[DocumentService, Depends(_get_documents)],
) -> list[DocumentView]:
    return await svc.list_documents(ctx, kb_id)


@router.get("/knowledge-bases/{kb_id}/documents/{document_id}", response_model=DocumentView)
async def get_document(
    kb_id: uuid.UUID,
    document_id: uuid.UUID,
    ctx: Annotated[AuthContext, Depends(current_context)],
    svc: Annotated[DocumentService, Depends(_get_documents)],
) -> DocumentView:
    del kb_id
    return await svc.get_document(ctx, document_id)


@router.delete(
    "/knowledge-bases/{kb_id}/documents/{document_id}",
    response_model=Ack,
    dependencies=[Depends(require_csrf)],
)
async def delete_document(
    kb_id: uuid.UUID,
    document_id: uuid.UUID,
    ctx: Annotated[AuthContext, Depends(current_context)],
    svc: Annotated[DocumentService, Depends(_get_documents)],
) -> Ack:
    del kb_id
    await svc.delete_document(ctx, document_id)
    return Ack(ok=True)


@router.get(
    "/knowledge-bases/{kb_id}/documents/{document_id}/versions",
    response_model=list[VersionView],
)
async def list_versions(
    kb_id: uuid.UUID,
    document_id: uuid.UUID,
    ctx: Annotated[AuthContext, Depends(current_context)],
    svc: Annotated[DocumentService, Depends(_get_documents)],
) -> list[VersionView]:
    del kb_id
    return await svc.list_versions(ctx, document_id)
