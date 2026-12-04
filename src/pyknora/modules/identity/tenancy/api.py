"""/workspaces、成员与注册审核的 HTTP 控制器。

W = /workspaces/{workspace_id}。成员与审核入口要求 WORKSPACE_ADMIN 并校验 CSRF。
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status

from pyknora.contracts.common import Ack, ApiResponse, Page
from pyknora.contracts.enums import UserStatus
from pyknora.contracts.identity import (
    AuthContext,
    AuthPrincipal,
    RegistrationReviewView,
    RolePatch,
    WorkspaceView,
)
from pyknora.modules.identity.accounts.registration import RegistrationService
from pyknora.modules.identity.accounts.schemas import RejectRegistrationInput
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


def get_registration(request: Request) -> RegistrationService:
    return request.app.state.container.registration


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
    "/{workspace_id}/members/create-user",
    response_model=ApiResponse[WorkspaceMemberView],
    status_code=status.HTTP_201_CREATED,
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


@router.delete("/{workspace_id}/members/{user_id}", response_model=ApiResponse[WorkspaceMemberView])
async def remove_member(
    request: Request,
    user_id: uuid.UUID,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    tenancy: Annotated[TenancyService, Depends(get_tenancy)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[WorkspaceMemberView]:
    """移除成员 = 停用：立刻失去访问权，可随时用 access 接口恢复。"""
    result = await tenancy.remove_member(ctx, user_id)
    return ApiResponse(data=result, request_id=request_id_of(request))


# ── 注册审核 ──────────────────────────────────────────────────────────────


@router.get(
    "/{workspace_id}/registrations",
    response_model=ApiResponse[list[RegistrationReviewView]],
)
async def list_registrations(
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    registration: Annotated[RegistrationService, Depends(get_registration)],
    review_status: Annotated[UserStatus, Query(alias="status")] = UserStatus.PENDING,
) -> ApiResponse[list[RegistrationReviewView]]:
    """查看账号（默认待审核）。任意工作区的管理员都能看，通过即归入本工作区。"""
    result = await registration.list_by_status(ctx, review_status)
    return ApiResponse(data=result, request_id=request_id_of(request))


@router.post(
    "/{workspace_id}/registrations/{user_id}/approve",
    response_model=ApiResponse[RegistrationReviewView],
)
async def approve_registration(
    request: Request,
    user_id: uuid.UUID,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    registration: Annotated[RegistrationService, Depends(get_registration)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[RegistrationReviewView]:
    result = await registration.approve(ctx, user_id)
    return ApiResponse(data=result, request_id=request_id_of(request))


@router.post(
    "/{workspace_id}/registrations/{user_id}/reject",
    response_model=ApiResponse[RegistrationReviewView],
)
async def reject_registration(
    request: Request,
    user_id: uuid.UUID,
    body: RejectRegistrationInput,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    registration: Annotated[RegistrationService, Depends(get_registration)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[RegistrationReviewView]:
    result = await registration.reject(ctx, user_id, body.reason)
    return ApiResponse(data=result, request_id=request_id_of(request))
