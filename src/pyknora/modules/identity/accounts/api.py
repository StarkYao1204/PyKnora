"""HTTP 控制器：/auth/*。

登录成功下发会话 Cookie 并轮换 CSRF；CSRF 用 double-submit（Cookie 值 + 请求
头比对），Cookie 命名与属性见 settings。
自助注册与验证码建管理员是公开接口（同样校验 CSRF），并按来源地址限流。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status

from pyknora.contracts.common import Ack, ApiResponse, CsrfView
from pyknora.contracts.identity import (
    AuthPrincipal,
    LoginInput,
    RegistrationView,
    SessionView,
    UserView,
)
from pyknora.modules.identity.accounts.registration import RegistrationService
from pyknora.modules.identity.accounts.schemas import (
    ChangePasswordInput,
    RegisterAdminInput,
    RegisterInput,
)
from pyknora.modules.identity.accounts.service import IdentityService
from pyknora.settings import Settings
from pyknora.shared.security.csrf import generate_csrf_token
from pyknora.shared.web.dependencies import (
    current_principal,
    get_identity,
    get_settings,
    require_csrf,
)
from pyknora.shared.web.request_context import request_id_of

router = APIRouter(prefix="/auth", tags=["auth"])


def get_registration(request: Request) -> RegistrationService:
    return request.app.state.container.registration


def _session_response(
    request: Request, response: Response, settings: Settings, result
) -> ApiResponse[SessionView]:
    """登录类接口的统一收尾：下发会话 Cookie、轮换 CSRF、组装会话视图。"""
    csrf_token = generate_csrf_token()
    _set_session_cookie(response, settings, result.session_token)
    _set_csrf_cookie(response, settings, csrf_token)
    return ApiResponse(
        data=SessionView(user=result.user, expires_at=result.expires_at, csrf_token=csrf_token),
        request_id=request_id_of(request),
    )


def _set_session_cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=settings.session_ttl_seconds,
        httponly=settings.session_cookie_httponly,
        secure=settings.session_cookie_secure,
        samesite=settings.session_cookie_samesite,
        path=settings.session_cookie_path,
    )


def _set_csrf_cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(
        key=settings.csrf_cookie_name,
        value=token,
        httponly=settings.session_cookie_httponly,
        secure=settings.session_cookie_secure,
        samesite=settings.session_cookie_samesite,
        path=settings.session_cookie_path,
    )


def _clear_cookies(response: Response, settings: Settings) -> None:
    response.delete_cookie(settings.session_cookie_name, path=settings.session_cookie_path)
    response.delete_cookie(settings.csrf_cookie_name, path=settings.session_cookie_path)


def _client_ip(request: Request) -> str:
    """Use the ASGI peer address after the server applies its trusted proxy policy."""
    return request.client.host if request.client else "unknown"


@router.get("/csrf", response_model=ApiResponse[CsrfView])
async def get_csrf(
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
) -> ApiResponse[CsrfView]:
    token = generate_csrf_token()
    _set_csrf_cookie(response, settings, token)
    return ApiResponse(data=CsrfView(csrf_token=token), request_id=request_id_of(request))


@router.post("/login", response_model=ApiResponse[SessionView])
async def login(
    request: Request,
    response: Response,
    body: LoginInput,
    settings: Annotated[Settings, Depends(get_settings)],
    identity: Annotated[IdentityService, Depends(get_identity)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[SessionView]:
    result = await identity.login(body.username, body.password, _client_ip(request))
    return _session_response(request, response, settings, result)


@router.post(
    "/register", response_model=ApiResponse[RegistrationView], status_code=status.HTTP_201_CREATED
)
async def register(
    request: Request,
    body: RegisterInput,
    registration: Annotated[RegistrationService, Depends(get_registration)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[RegistrationView]:
    """自助注册：账号建立后等待管理员审核，审核通过才能登录。"""
    result = await registration.register(
        username=body.username,
        password=body.password.get_secret_value(),
        display_name=body.display_name,
        client_ip=_client_ip(request),
    )
    return ApiResponse(data=result, request_id=request_id_of(request))


@router.post(
    "/register-admin",
    response_model=ApiResponse[SessionView],
    status_code=status.HTTP_201_CREATED,
)
async def register_admin(
    request: Request,
    response: Response,
    body: RegisterAdminInput,
    settings: Annotated[Settings, Depends(get_settings)],
    registration: Annotated[RegistrationService, Depends(get_registration)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[SessionView]:
    """验证码建管理员：新建工作区并成为它的管理员，成功即登录。"""
    result = await registration.register_admin(
        username=body.username,
        password=body.password.get_secret_value(),
        workspace_name=body.workspace_name,
        admin_code=body.admin_code,
        expected_code=settings.admin_register_code,
        display_name=body.display_name,
        client_ip=_client_ip(request),
    )
    return _session_response(request, response, settings, result)


@router.post("/logout", response_model=ApiResponse[Ack])
async def logout(
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
    identity: Annotated[IdentityService, Depends(get_identity)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[Ack]:
    token = request.cookies.get(settings.session_cookie_name)
    await identity.logout(token)
    _clear_cookies(response, settings)
    return ApiResponse(data=Ack(), request_id=request_id_of(request))


@router.get("/me", response_model=ApiResponse[UserView])
async def me(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    identity: Annotated[IdentityService, Depends(get_identity)],
) -> ApiResponse[UserView]:
    token = request.cookies.get(settings.session_cookie_name)
    user = await identity.get_user(token)
    return ApiResponse(data=user, request_id=request_id_of(request))


@router.post("/change-password", response_model=ApiResponse[Ack])
async def change_password(
    request: Request,
    body: ChangePasswordInput,
    principal: Annotated[AuthPrincipal, Depends(current_principal)],
    identity: Annotated[IdentityService, Depends(get_identity)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[Ack]:
    await identity.change_password(
        principal.user_id,
        body.current_password.get_secret_value(),
        body.new_password.get_secret_value(),
        principal.auth_session_id,
    )
    return ApiResponse(data=Ack(), request_id=request_id_of(request))
