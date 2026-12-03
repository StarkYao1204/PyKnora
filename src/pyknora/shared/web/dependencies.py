"""各模块 HTTP 路由共用的 FastAPI 依赖：设置、登录身份、授权上下文、CSRF、分页。

会话从 Cookie 解析并校验；授权上下文经 AuthzPort.resolve 得到（跨租户 403
在此拦截）；变更请求校验 CSRF。服务实例从 request.app.state.container 取，
容器由 app/container.py 装配。依赖注入用 Annotated 形式（FastAPI 推荐写法）。

模块自己的服务（如 TenancyService）由各模块的 api.py 自行定义 getter，
这里只放与具体模块无关的通用依赖，避免 shared 反向依赖业务模块。
"""

from __future__ import annotations

import uuid
from typing import Annotated, Protocol

from fastapi import Depends, Request
from fastapi.security import APIKeyHeader

from pyknora.contracts.enums import Role
from pyknora.contracts.identity import AuthContext, AuthPrincipal, AuthzPort
from pyknora.settings import Settings
from pyknora.shared.security.csrf import csrf_tokens_equal
from pyknora.shared.web.errors import csrf_invalid, forbidden, session_required
from pyknora.shared.web.pagination import PageRequest, page_request
from pyknora.shared.web.request_context import request_id_of


class SessionResolver(Protocol):
    """能从会话令牌解析出登录身份的服务（由 identity 模块提供实现）。"""

    async def resolve_session(self, token: str | None) -> AuthPrincipal | None: ...


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_identity(request: Request) -> SessionResolver:
    return request.app.state.container.identity


def get_authz(request: Request) -> AuthzPort:
    return request.app.state.container.authz


async def current_principal(
    request: Request,
    identity: Annotated[SessionResolver, Depends(get_identity)],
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


_csrf_header_scheme = APIKeyHeader(name="X-CSRF-Token", auto_error=False)


async def require_csrf(
    request: Request,
    csrf_header: Annotated[str | None, Depends(_csrf_header_scheme)] = None,
) -> None:
    """变更请求校验 X-CSRF-Token 与 CSRF Cookie 一致。"""
    settings = request.app.state.settings
    header = csrf_header or request.headers.get(settings.csrf_header_name)
    cookie = request.cookies.get(settings.csrf_cookie_name)
    if not header or not cookie or not csrf_tokens_equal(cookie, header):
        raise csrf_invalid()


def page_params(limit: int | None = None, cursor: str | None = None) -> PageRequest:
    return page_request(limit, cursor)
