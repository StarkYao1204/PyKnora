"""会话、授权与 CSRF 依赖。

会话从 Cookie 解析并校验；授权上下文经 AuthzPort.resolve 得到（跨租户 403
在此拦截）；变更请求校验 CSRF。所有服务从 request.app.state.container 取装配
好的实例，避免每请求重复构建。依赖注入用 Annotated 形式（FastAPI 推荐写法）。
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import Depends, Request

from pyknora.app.request_context import request_id_of
from pyknora.contracts.auth import AuthContext, AuthPrincipal
from pyknora.contracts.enums import Role
from pyknora.contracts.ports import AuthzPort
from pyknora.platform.identity.service import IdentityService
from pyknora.platform.model_config.service import ModelConfigService
from pyknora.platform.runtime_control.service import RuntimeControlService
from pyknora.platform.tenancy.service import TenancyService
from pyknora.settings import Settings
from pyknora.shared.security.csrf import csrf_tokens_equal
from pyknora.shared.web.errors import csrf_invalid, forbidden, session_required
from pyknora.shared.web.pagination import PageRequest, page_request


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_identity(request: Request) -> IdentityService:
    return request.app.state.container.identity


def get_authz(request: Request) -> AuthzPort:
    return request.app.state.container.authz


def get_tenancy(request: Request) -> TenancyService:
    return request.app.state.container.tenancy


def get_model_config(request: Request) -> ModelConfigService:
    return request.app.state.container.model_config_service


def get_runtime_control(request: Request) -> RuntimeControlService:
    return request.app.state.container.runtime_control


async def current_principal(
    request: Request,
    identity: Annotated[IdentityService, Depends(get_identity)],
) -> AuthPrincipal:
    """从 Cookie 解析会话并校验有效性，未登录/过期抛 401。"""
    settings = request.app.state.settings
    token = request.cookies.get(settings.session_cookie_name)
    principal = await identity.resolve_session(token)
    if principal is None:
        raise session_required()
    return principal


async def current_context(
    workspace_id: uuid.UUID,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(current_principal)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
) -> AuthContext:
    """解析成员角色得到授权上下文；跨租户或非成员抛 403。"""
    return await authz.resolve(principal, workspace_id, request_id_of(request))


def require_admin(ctx: Annotated[AuthContext, Depends(current_context)]) -> AuthContext:
    if ctx.role != Role.WORKSPACE_ADMIN:
        raise forbidden()
    return ctx


async def require_csrf(request: Request) -> None:
    """变更请求校验 X-CSRF-Token 与 CSRF Cookie 一致。"""
    settings = request.app.state.settings
    header = request.headers.get(settings.csrf_header_name)
    cookie = request.cookies.get(settings.csrf_cookie_name)
    if not header or not cookie or not csrf_tokens_equal(cookie, header):
        raise csrf_invalid()


def page_params(limit: int | None = None, cursor: str | None = None) -> PageRequest:
    return page_request(limit, cursor)
