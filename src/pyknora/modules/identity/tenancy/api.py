"""/workspaces、成员与 grants 的 HTTP 控制器。

W = /workspaces/{workspace_id}，K = W/knowledge-bases/{kb_id}；成员与库授权
变更入口要求 WORKSPACE_ADMIN 并校验 CSRF。
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from pyknora.contracts.common import Ack, ApiResponse, Page
from pyknora.contracts.identity import (
    AuthContext,
    AuthPrincipal,
    KbGrantInput,
    KbGrantView,
    MemberInput,
    RolePatch,
    WorkspaceView,
)
from pyknora.modules.identity.tenancy.schemas import (
    CreateWorkspaceUserInput,
    MemberAccessInput,
    ResetPasswordInput,
    WorkspaceMemberView,
)
from pyknora.modules.identity.tenancy.service import TenancyService
from pyknora.shared.web.dependencies import (
    current_context,
    current_principal,
    page_params,
    require_admin,
    require_csrf,
)
from pyknora.shared.web.pagination import PageRequest
from pyknora.shared.web.request_context import request_id_of

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


def get_tenancy(request: Request) -> TenancyService:
    return request.app.state.container.tenancy


@router.get("", response_model=ApiResponse[Page[WorkspaceView]])
async def list_workspaces(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(current_principal)],
    tenancy: Annotated[TenancyService, Depends(get_tenancy)],
    page: Annotated[PageRequest, Depends(page_params)],
) -> ApiResponse[Page[WorkspaceView]]:
    result = await tenancy.list_workspaces(principal, page.limit, page.cursor)
    return ApiResponse(data=result, request_id=request_id_of(request))


@router.get("/{workspace_id}", response_model=ApiResponse[WorkspaceView])
async def get_workspace(
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
    tenancy: Annotated[TenancyService, Depends(get_tenancy)],
) -> ApiResponse[WorkspaceView]:
    result = await tenancy.get_workspace(ctx)
    return ApiResponse(data=result, request_id=request_id_of(request))


@router.get("/{workspace_id}/members", response_model=ApiResponse[Page[WorkspaceMemberView]])
async def list_members(
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    tenancy: Annotated[TenancyService, Depends(get_tenancy)],
    page: Annotated[PageRequest, Depends(page_params)],
) -> ApiResponse[Page[WorkspaceMemberView]]:
    result = await tenancy.list_members(ctx, page.limit, page.cursor)
    return ApiResponse(data=result, request_id=request_id_of(request))


@router.post(
    "/{workspace_id}/members", response_model=ApiResponse[WorkspaceMemberView], status_code=201
)
async def add_member(
    request: Request,
    body: MemberInput,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    tenancy: Annotated[TenancyService, Depends(get_tenancy)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[WorkspaceMemberView]:
    result = await tenancy.add_member(ctx, body)
    return ApiResponse(data=result, request_id=request_id_of(request))


@router.post(
    "/{workspace_id}/members/create-user",
    response_model=ApiResponse[WorkspaceMemberView],
    status_code=201,
)
async def create_workspace_user(
    request: Request,
    body: CreateWorkspaceUserInput,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    tenancy: Annotated[TenancyService, Depends(get_tenancy)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[WorkspaceMemberView]:
    result = await tenancy.create_workspace_user(ctx, body)
    return ApiResponse(data=result, request_id=request_id_of(request))


@router.patch("/{workspace_id}/members/{user_id}", response_model=ApiResponse[WorkspaceMemberView])
async def patch_member(
    request: Request,
    user_id: uuid.UUID,
    body: RolePatch,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    tenancy: Annotated[TenancyService, Depends(get_tenancy)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[WorkspaceMemberView]:
    result = await tenancy.patch_member(ctx, user_id, body)
    return ApiResponse(data=result, request_id=request_id_of(request))


@router.put(
    "/{workspace_id}/members/{user_id}/access", response_model=ApiResponse[WorkspaceMemberView]
)
async def set_member_access(
    request: Request,
    user_id: uuid.UUID,
    body: MemberAccessInput,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    tenancy: Annotated[TenancyService, Depends(get_tenancy)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[WorkspaceMemberView]:
    result = await tenancy.set_member_access(ctx, user_id, enabled=body.enabled)
    return ApiResponse(data=result, request_id=request_id_of(request))


@router.post("/{workspace_id}/members/{user_id}/reset-password", response_model=ApiResponse[Ack])
async def reset_member_password(
    request: Request,
    user_id: uuid.UUID,
    body: ResetPasswordInput,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    tenancy: Annotated[TenancyService, Depends(get_tenancy)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[Ack]:
    await tenancy.reset_member_password(ctx, user_id, body.new_password.get_secret_value())
    return ApiResponse(data=Ack(), request_id=request_id_of(request))


@router.delete("/{workspace_id}/members/{user_id}", response_model=ApiResponse[Ack])
async def remove_member(
    request: Request,
    user_id: uuid.UUID,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    tenancy: Annotated[TenancyService, Depends(get_tenancy)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[Ack]:
    await tenancy.remove_member(ctx, user_id)
    return ApiResponse(data=Ack(), request_id=request_id_of(request))


@router.get(
    "/{workspace_id}/knowledge-bases/{kb_id}/grants",
    response_model=ApiResponse[Page[KbGrantView]],
)
async def list_grants(
    request: Request,
    kb_id: uuid.UUID,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    tenancy: Annotated[TenancyService, Depends(get_tenancy)],
    page: Annotated[PageRequest, Depends(page_params)],
) -> ApiResponse[Page[KbGrantView]]:
    result = await tenancy.list_grants(ctx, kb_id, page.limit, page.cursor)
    return ApiResponse(data=result, request_id=request_id_of(request))


@router.put(
    "/{workspace_id}/knowledge-bases/{kb_id}/grants/{user_id}",
    response_model=ApiResponse[KbGrantView],
)
async def put_grant(
    request: Request,
    kb_id: uuid.UUID,
    user_id: uuid.UUID,
    body: KbGrantInput,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    tenancy: Annotated[TenancyService, Depends(get_tenancy)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[KbGrantView]:
    result = await tenancy.put_grant(ctx, kb_id, user_id, body)
    return ApiResponse(data=result, request_id=request_id_of(request))


@router.delete(
    "/{workspace_id}/knowledge-bases/{kb_id}/grants/{user_id}",
    response_model=ApiResponse[Ack],
)
async def delete_grant(
    request: Request,
    kb_id: uuid.UUID,
    user_id: uuid.UUID,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    tenancy: Annotated[TenancyService, Depends(get_tenancy)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[Ack]:
    await tenancy.delete_grant(ctx, kb_id, user_id)
    return ApiResponse(data=Ack(), request_id=request_id_of(request))
